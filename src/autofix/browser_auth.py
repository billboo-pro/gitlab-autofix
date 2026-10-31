"""One local account and opaque, revocable, restart-persistent browser sessions.

No time-based session expiry. Only cookie digests are retained. Password recovery
is local administration; it revokes all sessions, including anonymous bootstrap state.
"""

import hashlib
import hmac
import re
import secrets
import time
import uuid
from dataclasses import dataclass

from werkzeug.security import check_password_hash, generate_password_hash

from autofix.monitoring_types import APIError, timestamp

TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
PASSWORD_HASH = re.compile(r"^scrypt:32768:8:1\$[A-Za-z0-9_-]{16,64}\$[a-f0-9]{128}$")


@dataclass(frozen=True)
class BrowserSession:
    token_hash: str
    csrf_token: str
    operator: dict | None
    cookie: str | None = None

    def dto(self):
        return {
            "authenticated": self.operator is not None,
            "operator": self.operator,
            "csrf_token": self.csrf_token,
            "observed_at": timestamp(now=True),
        }


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class BrowserAuthentication:
    def __init__(self, store):
        self.store = store

    def validate_account(self):
        with self.store.snapshot() as connection:
            account = connection.execute(
                "SELECT * FROM dashboard_account WHERE singleton=1"
            ).fetchone()
        if (
            not account
            or not PASSWORD_HASH.fullmatch(account["password_hash"])
            or not 1 <= len(account["username"]) <= 128
        ):
            raise RuntimeError(
                "Monitoring requires a valid locally provisioned account; "
                "use autofix monitoring account-create"
            )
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
            if connection.execute("SELECT 1 FROM dashboard_account").fetchone():
                raise APIError(409, "account_exists", "The local dashboard account already exists.")
            connection.execute(
                "INSERT INTO dashboard_account VALUES (1,?,?,?,1)", (account_id, username, encoded)
            )
        return {"id": account_id, "username": username}

    def reset_password(self, password):
        encoded = self._password(password)
        with self.store.transaction() as connection:
            if not connection.execute("SELECT 1 FROM dashboard_account").fetchone():
                raise APIError(409, "account_missing", "Provision the local account first.")
            connection.execute(
                "UPDATE dashboard_account SET password_hash=?,version=version+1", (encoded,)
            )
            connection.execute("DELETE FROM browser_sessions")
            connection.execute("DELETE FROM login_throttle")

    def _current(self, connection, token):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return None
        row = connection.execute(
            "SELECT s.*,a.id AS operator_id,a.username FROM browser_sessions s "
            "LEFT JOIN dashboard_account a ON a.id=s.account_id "
            "AND a.version=s.account_version WHERE s.token_hash=?",
            (digest(token),),
        ).fetchone()
        if row is None or (row["account_id"] is not None and row["operator_id"] is None):
            return None
        operator = (
            {"id": row["operator_id"], "username": row["username"]} if row["operator_id"] else None
        )
        return BrowserSession(row["token_hash"], row["csrf_token"], operator)

    @staticmethod
    def _create(connection, account=None):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        connection.execute(
            "INSERT INTO browser_sessions VALUES (?,?,?,?,?)",
            (
                digest(token),
                csrf,
                account["id"] if account else None,
                account["version"] if account else None,
                time.time(),
            ),
        )
        operator = {"id": account["id"], "username": account["username"]} if account else None
        return BrowserSession(digest(token), csrf, operator, token)

    def session(self, token=None):
        with self.store.transaction() as connection:
            current = self._current(connection, token)
            if current:
                return current
            # Bound anonymous bootstrap storage, never time-expire authenticated sessions.
            connection.execute(
                "DELETE FROM browser_sessions WHERE token_hash IN "
                "(SELECT token_hash FROM browser_sessions WHERE account_id IS NULL "
                "ORDER BY created DESC LIMIT -1 OFFSET 255)"
            )
            return self._create(connection)

    def require(self, token):
        with self.store.snapshot() as connection:
            current = self._current(connection, token)
        if not current or current.operator is None:
            raise APIError(
                401, "authentication_required", "Sign in with the local dashboard account."
            )
        return current

    def csrf(self, token, csrf):
        with self.store.snapshot() as connection:
            current = self._current(connection, token)
        if (
            current is None
            or not isinstance(csrf, str)
            or not hmac.compare_digest(current.csrf_token.encode(), csrf.encode())
        ):
            raise APIError(
                403, "csrf_invalid", "Current session-bound CSRF credentials are required."
            )
        return current

    def login(self, token, csrf, username, password):
        self.csrf(token, csrf)
        now = time.time()
        with self.store.transaction() as connection:
            throttle = connection.execute(
                "SELECT * FROM login_throttle WHERE singleton=1"
            ).fetchone()
            if throttle and throttle["blocked_until"] > now:
                raise APIError(
                    429,
                    "login_throttled",
                    "Too many login attempts; try again later.",
                    retry_after=max(1, int(throttle["blocked_until"] - now + 1)),
                )
            attempts = (
                throttle["attempts"] if throttle and now - throttle["window_started"] < 60 else 0
            )
            started = throttle["window_started"] if attempts else now
            attempts += 1
            connection.execute(
                "INSERT OR REPLACE INTO login_throttle VALUES (1,?,?,?)",
                (started, attempts, now + 60 if attempts >= 5 else 0),
            )
            account = connection.execute(
                "SELECT * FROM dashboard_account WHERE singleton=1"
            ).fetchone()
        # Hash verification runs outside the SQLite write lock. An account reset or
        # session revocation winning this race is checked again before sign-in commits.
        valid = bool(account and check_password_hash(account["password_hash"], password))
        valid = valid and hmac.compare_digest(account["username"].encode(), username.encode())
        if not valid:
            raise APIError(401, "login_invalid", "Invalid username or password.")
        with self.store.transaction() as connection:
            current = self._current(connection, token)
            fresh = connection.execute(
                "SELECT * FROM dashboard_account WHERE singleton=1"
            ).fetchone()
            if (
                not current
                or fresh["version"] != account["version"]
                or not hmac.compare_digest(current.csrf_token.encode(), csrf.encode())
            ):
                raise APIError(
                    401, "login_invalid", "Login state changed; bootstrap and sign in again."
                )
            connection.execute("DELETE FROM browser_sessions WHERE token_hash=?", (digest(token),))
            connection.execute("DELETE FROM login_throttle")
            return self._create(connection, fresh)

    def logout(self, token, csrf):
        self.csrf(token, csrf)
        with self.store.transaction() as connection:
            connection.execute("DELETE FROM browser_sessions WHERE token_hash=?", (digest(token),))
