"""Individual accounts and opaque, revocable, restart-persistent browser sessions.

No time-based session expiry. Only cookie digests are retained. Local administration
revokes only the selected account; sessions are bound to local/private audiences.
"""

import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from functools import wraps

from werkzeug.security import check_password_hash, generate_password_hash

from autofix.monitoring_types import APIError, timestamp
from autofix.security_audit import AuditEvent, SecurityAudit, audience_category, safe_reason

TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
PASSWORD_HASH = re.compile(r"^scrypt:32768:8:1\$[A-Za-z0-9_-]{16,64}\$[a-f0-9]{128}$")
# Not an account credential: unknown usernames still pay the real verifier cost.
DUMMY_PASSWORD_HASH = "scrypt:32768:8:1$" + "x" * 16 + "$" + "0" * 128


@dataclass(frozen=True)
class BrowserSession:
    token_hash: str
    csrf_token: str
    operator: dict | None
    cookie: str | None = None
    audience: str = "local"

    def dto(self):
        return {
            "authenticated": self.operator is not None,
            "operator": self.operator,
            "csrf_token": self.csrf_token,
            "observed_at": timestamp(now=True),
        }


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def local_administration(kind):
    def decorate(operation):
        @wraps(operation)
        def apply(self, *args, **kwargs):
            self.store.automation.owner_epoch()
            try:
                return operation(self, *args, **kwargs)
            except APIError as error:
                self.audit.record(
                    AuditEvent(
                        kind,
                        principal_kind="local_cli",
                        principal_id=str(os.getuid()),
                        resource_kind="account",
                        outcome="refused",
                        reason_code=safe_reason(error.code),
                    )
                )
                raise

        return apply

    return decorate


class BrowserAuthentication:
    def __init__(self, store, *, audit=None):
        self.store = store
        self.audit = audit if audit is not None else SecurityAudit(store)

    def validate_account(self):
        with self.store.snapshot() as connection:
            accounts = connection.execute(
                "SELECT * FROM dashboard_accounts WHERE enabled=1"
            ).fetchall()
        if not accounts or any(
            not PASSWORD_HASH.fullmatch(account["password_hash"])
            or not 1 <= len(account["username"]) <= 128
            for account in accounts
        ):
            raise RuntimeError(
                "Monitoring requires a valid locally provisioned account; "
                "use autofix monitoring account-create"
            )
        for account in accounts:
            try:
                uuid.UUID(account["id"])
            except ValueError as exc:
                raise RuntimeError("Monitoring account configuration is invalid") from exc

    @staticmethod
    def _password(password):
        if not isinstance(password, str) or not 12 <= len(password) <= 1024:
            raise APIError(
                422, "password_invalid", "Use a new password between 12 and 1024 characters."
            )
        return generate_password_hash(password, method="scrypt:32768:8:1")

    def _admin_event(self, connection, kind, account_id):
        self.audit.record(
            AuditEvent(
                kind,
                principal_kind="local_cli",
                principal_id=str(os.getuid()),
                resource_kind="account",
                resource_id=account_id,
            ),
            connection=connection,
        )

    @local_administration("account_create")
    def provision(self, username, password):
        if (
            not isinstance(username, str)
            or not 1 <= len(username) <= 128
            or username != username.strip()
            or any(ord(c) < 32 for c in username)
        ):
            raise APIError(
                422, "username_invalid", "Use a bounded local username without control characters."
            )
        encoded = self._password(password)
        account_id = str(uuid.uuid4())
        with self.store.transaction() as connection:
            self.store.automation.owner_epoch(connection)
            if connection.execute(
                "SELECT 1 FROM dashboard_accounts WHERE username=?", (username,)
            ).fetchone():
                raise APIError(409, "account_exists", "This dashboard username already exists.")
            connection.execute(
                "INSERT INTO dashboard_accounts(id,username,password_hash,version) "
                "VALUES (?,?,?,1)",
                (account_id, username, encoded),
            )
            self._admin_event(connection, "account_create", account_id)
        return {"id": account_id, "username": username}

    @staticmethod
    def _account(connection, username=None):
        if username is None:
            rows = connection.execute("SELECT * FROM dashboard_accounts LIMIT 2").fetchall()
            if len(rows) > 1:
                raise APIError(422, "account_required", "Choose an explicit dashboard username.")
            account = rows[0] if rows else None
        else:
            account = connection.execute(
                "SELECT * FROM dashboard_accounts WHERE username=?", (username,)
            ).fetchone()
        if account is None:
            raise APIError(409, "account_missing", "The selected dashboard account does not exist.")
        return account

    @local_administration("password_reset")
    def reset_password(self, password, *, username=None):
        encoded = self._password(password)
        with self.store.transaction() as connection:
            self.store.automation.owner_epoch(connection)
            account = self._account(connection, username)
            connection.execute(
                "UPDATE dashboard_accounts SET password_hash=?,version=version+1 WHERE id=?",
                (encoded, account["id"]),
            )
            connection.execute("DELETE FROM browser_sessions WHERE account_id=?", (account["id"],))
            connection.execute(
                "DELETE FROM account_login_throttle WHERE username_hash=?",
                (digest(account["username"]),),
            )
            self._admin_event(connection, "password_reset", account["id"])

    @local_administration("account_recover")
    def recover_account(self, username, password):
        """Explicit OS-owner recovery, never a password-reset or HTTP enable bypass."""
        if not isinstance(username, str) or not username:
            raise APIError(422, "account_required", "Select an explicit disabled account.")
        with self.store.snapshot() as connection:
            self.store.automation.owner_epoch(connection)
            account = self._account(connection, username)
            if account["enabled"]:
                raise APIError(
                    409, "account_not_disabled", "Use password reset for an enabled account."
                )
        encoded = self._password(password)
        if check_password_hash(account["password_hash"], password):
            raise APIError(422, "password_reused", "Recovery requires a new password.")
        with self.store.transaction() as connection:
            self.store.automation.owner_epoch(connection)
            fresh = self._account(connection, username)
            if (
                fresh["enabled"]
                or fresh["id"] != account["id"]
                or fresh["version"] != account["version"]
                or fresh["password_hash"] != account["password_hash"]
            ):
                raise APIError(
                    409, "account_changed", "The selected account changed; review again."
                )
            connection.execute(
                "UPDATE dashboard_accounts SET enabled=1,password_hash=?,version=version+1 "
                "WHERE id=?",
                (encoded, account["id"]),
            )
            connection.execute("DELETE FROM browser_sessions WHERE account_id=?", (account["id"],))
            connection.execute(
                "DELETE FROM account_login_throttle WHERE username_hash=?",
                (digest(account["username"]),),
            )
            self._admin_event(connection, "account_recover", account["id"])
        return {"id": account["id"], "username": account["username"]}

    @local_administration("account_disable")
    def disable(self, username):
        with self.store.transaction() as connection:
            self.store.automation.owner_epoch(connection)
            account = self._account(connection, username)
            connection.execute(
                "UPDATE dashboard_accounts SET enabled=0,version=version+1 WHERE id=?",
                (account["id"],),
            )
            connection.execute("DELETE FROM browser_sessions WHERE account_id=?", (account["id"],))
            self._admin_event(connection, "account_disable", account["id"])

    @local_administration("session_revoke")
    def revoke_sessions(self, username):
        with self.store.transaction() as connection:
            self.store.automation.owner_epoch(connection)
            account = self._account(connection, username)
            connection.execute(
                "UPDATE dashboard_accounts SET version=version+1 WHERE id=?", (account["id"],)
            )
            connection.execute("DELETE FROM browser_sessions WHERE account_id=?", (account["id"],))
            self._admin_event(connection, "session_revoke", account["id"])

    def accounts(self):
        with self.store.snapshot() as connection:
            return [
                {"id": row["id"], "username": row["username"], "enabled": bool(row["enabled"])}
                for row in connection.execute(
                    "SELECT id,username,enabled FROM dashboard_accounts ORDER BY username"
                )
            ]

    def _current(self, connection, token, audience="local"):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return None
        return self._stored(connection, digest(token), audience)

    @staticmethod
    def _stored(connection, token_hash, audience="local"):
        row = connection.execute(
            "SELECT s.*,a.id AS operator_id,a.username FROM browser_sessions s "
            "LEFT JOIN dashboard_accounts a ON a.id=s.account_id "
            "AND a.version=s.account_version AND a.enabled=1 WHERE s.token_hash=? AND s.audience=?",
            (token_hash, audience),
        ).fetchone()
        if row is None or (row["account_id"] is not None and row["operator_id"] is None):
            return None
        operator = (
            {"id": row["operator_id"], "username": row["username"]} if row["operator_id"] else None
        )
        return BrowserSession(row["token_hash"], row["csrf_token"], operator, audience=audience)

    def authorize(self, connection, proof, *, authenticated=True):
        """Recheck a previously verified browser principal inside effect admission."""
        current = self._stored(connection, proof.token_hash, proof.audience)
        if (
            not current
            or (authenticated and current.operator is None)
            or current.operator != proof.operator
            or not hmac.compare_digest(current.csrf_token, proof.csrf_token)
        ):
            raise APIError(
                401, "authentication_required", "Sign in with an enabled dashboard account."
            )
        return current

    @staticmethod
    def _create(connection, account=None, audience="local"):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        connection.execute(
            "INSERT INTO browser_sessions(token_hash,csrf_token,account_id,account_version,created,"
            "audience) VALUES (?,?,?,?,?,?)",
            (
                digest(token),
                csrf,
                account["id"] if account else None,
                account["version"] if account else None,
                time.time(),
                audience,
            ),
        )
        operator = {"id": account["id"], "username": account["username"]} if account else None
        return BrowserSession(digest(token), csrf, operator, token, audience)

    def session(self, token=None, *, audience="local"):
        with self.store.transaction() as connection:
            current = self._current(connection, token, audience)
            if current:
                self.audit.record(
                    self._session_event("access_poll", current), connection=connection
                )
                return current
            # Bound anonymous bootstrap storage, never time-expire authenticated sessions.
            connection.execute(
                "DELETE FROM browser_sessions WHERE token_hash IN "
                "(SELECT token_hash FROM browser_sessions WHERE account_id IS NULL "
                "ORDER BY created DESC LIMIT -1 OFFSET 255)"
            )
            current = self._create(connection, audience=audience)
            self.audit.record(self._session_event("access_poll", current), connection=connection)
            return current

    @staticmethod
    def _session_event(kind, session):
        return AuditEvent(
            kind,
            principal_kind="dashboard_operator" if session.operator else "anonymous",
            principal_id=session.operator["id"] if session.operator else None,
            audience=audience_category(session.audience),
        )

    def require(self, token, *, audience="local"):
        with self.store.snapshot() as connection:
            current = self._current(connection, token, audience)
        if not current or current.operator is None:
            raise APIError(
                401, "authentication_required", "Sign in with the local dashboard account."
            )
        return current

    def csrf(self, token, csrf, *, audience="local"):
        with self.store.snapshot() as connection:
            current = self._current(connection, token, audience)
        if (
            current is None
            or not isinstance(csrf, str)
            or not hmac.compare_digest(current.csrf_token.encode(), csrf.encode())
        ):
            raise APIError(
                403, "csrf_invalid", "Current session-bound CSRF credentials are required."
            )
        return current

    def login(self, token, csrf, username, password, *, audience="local"):
        try:
            return self._login(token, csrf, username, password, audience=audience)
        except APIError as error:
            self.audit.record(
                AuditEvent(
                    "login",
                    audience=audience_category(audience),
                    outcome="refused",
                    reason_code=safe_reason(error.code),
                )
            )
            error.audit_recorded = True
            raise

    def _login(self, token, csrf, username, password, *, audience="local"):
        self.csrf(token, csrf, audience=audience)
        now = time.time()
        username_hash = digest(username)
        with self.store.transaction() as connection:
            global_throttle = connection.execute(
                "SELECT * FROM login_throttle WHERE singleton=1"
            ).fetchone()
            throttle = connection.execute(
                "SELECT * FROM account_login_throttle WHERE username_hash=?", (username_hash,)
            ).fetchone()
            for value in (global_throttle, throttle):
                if value and value["blocked_until"] > now:
                    raise APIError(
                        429,
                        "login_throttled",
                        "Too many login attempts; try again later.",
                        retry_after=max(1, int(value["blocked_until"] - now + 1)),
                    )
            global_attempts, global_started = self._throttle_attempt(global_throttle, now)
            attempts, started = self._throttle_attempt(throttle, now)
            connection.execute(
                "INSERT OR REPLACE INTO login_throttle VALUES (1,?,?,?)",
                (global_started, global_attempts, now + 60 if global_attempts >= 100 else 0),
            )
            connection.execute(
                "INSERT OR REPLACE INTO account_login_throttle VALUES (?,?,?,?)",
                (username_hash, started, attempts, now + 60 if attempts >= 5 else 0),
            )
            connection.execute(
                "DELETE FROM account_login_throttle WHERE username_hash IN "
                "(SELECT username_hash FROM account_login_throttle "
                "ORDER BY window_started DESC LIMIT -1 OFFSET 1024)"
            )
            account = connection.execute(
                "SELECT * FROM dashboard_accounts WHERE username=?", (username,)
            ).fetchone()
        # Hash verification runs outside the SQLite write lock. An account reset or
        # session revocation winning this race is checked again before sign-in commits.
        matched = check_password_hash(
            account["password_hash"] if account else DUMMY_PASSWORD_HASH, password
        )
        valid = bool(account and account["enabled"] and matched)
        valid = valid and hmac.compare_digest(account["username"].encode(), username.encode())
        if not valid:
            raise APIError(401, "login_invalid", "Invalid username or password.")
        with self.store.transaction() as connection:
            current = self._current(connection, token, audience)
            fresh = connection.execute(
                "SELECT * FROM dashboard_accounts WHERE id=?", (account["id"],)
            ).fetchone()
            if (
                not current
                or not fresh
                or not fresh["enabled"]
                or fresh["version"] != account["version"]
                or not hmac.compare_digest(current.csrf_token.encode(), csrf.encode())
            ):
                raise APIError(
                    401, "login_invalid", "Login state changed; bootstrap and sign in again."
                )
            connection.execute("DELETE FROM browser_sessions WHERE token_hash=?", (digest(token),))
            connection.execute(
                "DELETE FROM account_login_throttle WHERE username_hash=?", (username_hash,)
            )
            session = self._create(connection, fresh, audience)
            self.audit.record(self._session_event("login", session), connection=connection)
            return session

    @staticmethod
    def _throttle_attempt(value, now):
        attempts = value["attempts"] if value and now - value["window_started"] < 60 else 0
        return attempts + 1, value["window_started"] if attempts else now

    def logout(self, token, csrf, *, audience="local"):
        try:
            self.csrf(token, csrf, audience=audience)
            with self.store.transaction() as connection:
                current = self._current(connection, token, audience)
                if not current or not hmac.compare_digest(
                    current.csrf_token.encode(), csrf.encode()
                ):
                    raise APIError(401, "authentication_required", "Sign in again before logout.")
                connection.execute(
                    "DELETE FROM browser_sessions WHERE token_hash=?", (digest(token),)
                )
                self.audit.record(self._session_event("logout", current), connection=connection)
        except APIError as error:
            self.audit.record(
                AuditEvent(
                    "logout",
                    audience=audience_category(audience),
                    outcome="refused",
                    reason_code=safe_reason(error.code),
                )
            )
            error.audit_recorded = True
            raise
