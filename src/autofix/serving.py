"""Own restricted Waitress applications, their request work, and exactly one Runtime.

Waitress 3.0.2 is pinned: this embedding uses its socket map and dispatcher interfaces.
One I/O loop serves distinct WSGI applications, never a Host-based application router.
Listener close is NOT request shutdown. Ownership outlives admitted WSGI work, dispatcher
threads, and finally automation cleanup/finalization, without a shutdown deadline.
"""

import json
import threading
import uuid
from http import HTTPStatus

from waitress import create_server, wasyncore
from waitress.channel import HTTPChannel
from waitress.server import BaseWSGIServer
from waitress.task import ErrorTask, ThreadedTaskDispatcher


class _JSONErrorTask(ErrorTask):
    def execute(self):
        code = self.request.error.code
        reason = "request_too_large" if code == 413 else "invalid_request"
        body = json.dumps(
            {
                "error": {
                    "code": reason,
                    "message": "Request could not be accepted.",
                    "fields": [],
                    "related_job_ids": [],
                },
                "action_id": None,
                "request_id": str(uuid.uuid4()),
            }
        ).encode()
        self.status = f"{code} {HTTPStatus(code).phrase}"
        self.response_headers.extend(
            [
                ("Content-Type", "application/json"),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
            ]
        )
        self.set_close_on_finish()
        self.content_length = len(body)
        # Queue this small protocol response atomically. Separate header/body
        # writes can race the channel's error-close path while unread body bytes
        # remain, producing a header-only response and TCP reset.
        self.channel.write_soon(self.build_response_header() + body)
        self.wrote_header = True
        self.content_bytes_written = len(body)


class _MonitoringChannel(HTTPChannel):
    error_task_class = _JSONErrorTask


class _Admission:
    def __init__(self):
        self.condition = threading.Condition()
        self.open = False
        self.active = 0

    def wrap(self, application):
        def serve(environ, start_response):
            with self.condition:
                admitted = self.open
                if admitted:
                    self.active += 1
            if not admitted:
                body = json.dumps(
                    {
                        "error": {
                            "code": "service_stopping",
                            "message": "HTTP admission is unavailable.",
                            "fields": [],
                            "related_job_ids": [],
                        },
                        "action_id": None,
                        "request_id": str(uuid.uuid4()),
                    }
                ).encode()
                start_response(
                    "503 Service Unavailable",
                    [
                        ("Content-Type", "application/json"),
                        ("Cache-Control", "no-store"),
                        ("Content-Length", str(len(body))),
                        ("Retry-After", "1"),
                    ],
                )
                yield body
                return
            result = None
            try:
                result = application(environ, start_response)
                yield from result
            finally:
                try:
                    if result is not None and hasattr(result, "close"):
                        result.close()
                finally:
                    with self.condition:
                        self.active -= 1
                        self.condition.notify_all()

        return serve

    def close(self):
        with self.condition:
            self.open = False

    def drain(self):
        with self.condition:
            while self.active:
                self.condition.wait()


class HTTPServing:
    def __init__(
        self,
        runtime,
        webhook_app,
        monitoring_app=None,
        *,
        webhook_address=None,
        monitoring_address=None,
    ):
        self.runtime = runtime
        self.applications = {"webhook": webhook_app}
        self.requested = {
            "webhook": webhook_address or (runtime.settings.host, runtime.settings.port)
        }
        if monitoring_app is not None:
            address = monitoring_address or ("127.0.0.1", runtime.settings.monitoring_port)
            if address[0] != "127.0.0.1":
                raise ValueError("Monitoring must bind the explicit loopback address 127.0.0.1")
            self.applications["monitoring"] = monitoring_app
            self.requested["monitoring"] = address
        self.addresses = {}
        self._map = {}
        self._servers = []
        self._dispatchers = []
        self._admission = _Admission()
        self._closing = threading.Event()
        self._accept_closed = threading.Event()
        self._stop_io = threading.Event()
        self._exited = threading.Event()
        self._close_lock = threading.Lock()
        self._thread = None
        self._failure = None
        self._closed = False
        self._shutdown_requested = False

    @classmethod
    def for_runtime(cls, runtime, **addresses):
        from autofix.app import create_app
        from autofix.browser_auth import BrowserAuthentication
        from autofix.evidence import ensure_directory
        from autofix.monitoring import MonitoringQueries
        from autofix.monitoring_app import create_monitoring_app

        settings = runtime.settings
        monitoring = None
        if settings.monitoring_enabled:
            settings.validate_monitoring()
            authentication = BrowserAuthentication(runtime.store)
            authentication.validate_account()
            ensure_directory(settings.state_dir, "monitoring-files")
            monitoring = create_monitoring_app(
                settings,
                authentication,
                MonitoringQueries(settings, runtime.store, runtime),
                runtime.controls,
            )
        serving = cls(
            runtime, create_app(settings, runtime.intake, runtime.healthy), monitoring, **addresses
        )
        runtime.receiver_observer = serving.healthy
        return serving

    def start(self):
        if self._thread is not None or self._closed:
            raise RuntimeError("HTTP serving has already been started or closed")
        try:
            # Bind ALL listeners before starting automation or accepting application work.
            for name, application in self.applications.items():
                dispatcher = ThreadedTaskDispatcher()
                self._dispatchers.append(dispatcher)
                host, port = self.requested[name]
                previous_fds = set(self._map)
                create_server(
                    self._admission.wrap(application),
                    map=self._map,
                    _dispatcher=dispatcher,
                    host=host,
                    port=port,
                    ipv6=name == "webhook",
                    threads=4,
                    clear_untrusted_proxy_headers=True,
                    asyncore_loop_timeout=0.1,
                    max_request_body_size=(
                        16384 if name == "monitoring" else self.runtime.settings.max_body_bytes
                    ),
                )
                # A legacy webhook hostname may resolve to several IPv4/IPv6
                # sockets. Own each native listener instead of a MultiSocketServer
                # wrapper whose close() would close the shared monitoring map too.
                listeners = [
                    listener
                    for fd, listener in self._map.items()
                    if fd not in previous_fds and isinstance(listener, BaseWSGIServer)
                ]
                if not listeners:
                    raise RuntimeError("HTTP listener binding produced no owned socket")
                self._servers.extend(listeners)
                for listener in listeners:
                    if name == "monitoring":
                        listener.channel_class = _MonitoringChannel
                first = listeners[0]
                self.addresses[name] = (first.effective_host, int(first.effective_port))
            self.runtime.start()
            for dispatcher in self._dispatchers:
                dispatcher.set_thread_count(4)
            with self._admission.condition:
                self._admission.open = True
            self._thread = threading.Thread(target=self._run, name="http-listeners", daemon=True)
            self._thread.start()
        except BaseException:
            self.stop()
            raise

    def _run(self):
        try:
            while not self._stop_io.is_set():
                if self._closing.is_set() and not self._accept_closed.is_set():
                    for server in self._servers:
                        # Stop listeners, retaining triggers and channels for response draining.
                        wasyncore.dispatcher.close(server)
                    self._accept_closed.set()
                if not self._closing.is_set() and any(
                    server.socket is None or server.socket.fileno() < 0 for server in self._servers
                ):
                    raise RuntimeError("An HTTP listener stopped unexpectedly")
                wasyncore.loop(timeout=0.1, count=1, map=self._map)
        except BaseException as exc:
            self._failure = exc
            self._admission.close()
        finally:
            self._accept_closed.set()
            self._exited.set()

    def healthy(self):
        return bool(
            self._thread
            and self._thread.is_alive()
            and not self._closing.is_set()
            and self._failure is None
        )

    def wait(self):
        while not self._shutdown_requested and not self._exited.wait(0.1):
            pass
        if self._failure:
            raise RuntimeError("HTTP serving failed; both listeners must stop") from self._failure

    def request_stop(self):
        # Signal handlers only set a Python flag; no reentrant locks or shutdown work.
        self._shutdown_requested = True

    def stop(self):
        with self._close_lock:
            if self._closed:
                return
            self._admission.close()
            self._closing.set()
            if self._thread:
                self._accept_closed.wait()
            if self._failure:
                # A failed I/O loop cannot drain output backpressure. Closing channels
                # unblocks writers; request work must still exit before ownership ends.
                wasyncore.close_all(self._map)
            # An in-flight control may still be fetching GitLab or committing its result.
            self._admission.drain()
            self._stop_io.set()
            if self._thread:
                self._thread.join()
            for dispatcher in self._dispatchers:
                dispatcher.shutdown(timeout=1)
                # Waitress's finite timeout is not proof of quiescence. Keep ownership.
                with dispatcher.lock:
                    while dispatcher.threads:
                        dispatcher.thread_exit_cv.wait()
            wasyncore.close_all(self._map)
            self.runtime.stop()
            self._closed = True
