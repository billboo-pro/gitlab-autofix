import os
import re
import tomllib
import uuid
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from autofix.models import DEFAULT_ISSUE_LABEL, Project


class ConfigError(ValueError):
    pass


def positive_int(value: str | int, name: str, minimum: int = 1) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if result < minimum:
        raise ConfigError(f"{name} must be at least {minimum}")
    return result


def boolean(value: str, name: str) -> bool:
    if value.lower() in {"true", "1", "yes"}:
        return True
    if value.lower() in {"false", "0", "no"}:
        return False
    raise ConfigError(f"{name} must be true or false")


def absolute_path(value: str, root: Path) -> Path:
    path = Path(value).expanduser()
    return (root / path).resolve() if not path.is_absolute() else path.resolve()


def load_projects(path: Path) -> dict[int, Project]:
    if not path.is_file():
        raise ConfigError(f"Missing {path}; copy config/projects.example.toml and edit it first")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}") from exc
    projects = {}
    for entry in raw.get("projects", []):
        project_id = positive_int(entry.get("id", 0), "project id")
        project_path = entry.get("path", "")
        if not isinstance(project_path, str) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", project_path
        ):
            raise ConfigError("Each project needs a namespace/path (for example team/service)")
        if project_id in projects:
            raise ConfigError(f"Duplicate project id {project_id}")
        reviewers = entry.get("reviewer_user_ids", [])
        if not isinstance(reviewers, list) or any(
            type(value) is not int or value < 1 for value in reviewers
        ):
            raise ConfigError("reviewer_user_ids must be a list of positive GitLab user IDs")
        owner_id = entry.get("automation_owner_id")
        if owner_id is not None and (
            type(owner_id) is not int or not 1 <= owner_id < 2**63
        ):
            raise ConfigError("automation_owner_id must be a positive GitLab user ID")
        issue_label = entry.get("issue_label", DEFAULT_ISSUE_LABEL)
        if (
            not isinstance(issue_label, str)
            or not 1 <= len(issue_label) <= 255
            or issue_label != issue_label.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in issue_label)
        ):
            raise ConfigError("issue_label must be a bounded, control-free label")
        projects[project_id] = Project(
            id=project_id,
            path=project_path,
            default_branch=entry.get("default_branch", "main"),
            clone_url=entry.get("clone_url", ""),
            instructions=entry.get("instructions", ""),
            reviewer_user_ids=tuple(dict.fromkeys(reviewers)),
            automation_owner_id=owner_id,
            issue_label=issue_label,
        )
    if not projects:
        raise ConfigError("Configure at least one [[projects]] entry")
    return projects


def project_owner_id(settings, project_id: int) -> int | None:
    """Project-specific Automation Owner, falling back to the configured owner."""
    project = settings.projects.get(project_id)
    if project is None:
        return None
    return project.automation_owner_id or settings.user_id


def project_issue_label(settings, project_id: int) -> str:
    project = settings.projects.get(project_id)
    return project.issue_label if project is not None else DEFAULT_ISSUE_LABEL


@dataclass(frozen=True)
class PostgresConfig:
    projects: frozenset[int] = frozenset()
    host: str = "127.0.0.1"
    port: int = 55432
    user: str = "autofix_controller"
    password: str = field(default="", repr=False)
    instance_id: str = ""
    psql: str = "/usr/bin/psql"
    memory_mb: int = 512

    @classmethod
    def load(cls, env: dict, projects: dict[int, Project], max_agents: int):
        selected = str(env.get("TEST_PG_PROJECT_IDS") or "").strip()
        password = str(env.get("TEST_PG_ADMIN_PASSWORD") or "")
        identity = str(env.get("TEST_PG_INSTANCE_ID") or "").strip()
        if not (selected or password or identity):
            return None
        try:
            ids = frozenset(
                positive_int(item.strip(), "TEST_PG_PROJECT_IDS")
                for item in selected.split(",")
                if item.strip()
            )
            identity = str(uuid.UUID(identity))
        except ValueError as exc:
            raise ConfigError("TEST_PG_PROJECT_IDS and TEST_PG_INSTANCE_ID must be valid") from exc
        if ids - projects.keys():
            raise ConfigError("TEST_PG_PROJECT_IDS must be configured projects")
        if ids and not 1 <= max_agents <= 2:
            raise ConfigError("The PostgreSQL test capability supports MAX_AGENTS of 1 or 2")
        host = str(env.get("TEST_PG_HOST") or "127.0.0.1")
        if host != "127.0.0.1":
            raise ConfigError("TEST_PG_HOST must be the explicit loopback address 127.0.0.1")
        port = positive_int(env.get("TEST_PG_PORT") or 55432, "TEST_PG_PORT", 1024)
        if port > 65535:
            raise ConfigError("TEST_PG_PORT must be at most 65535")
        user = str(env.get("TEST_PG_ADMIN_USER") or "autofix_controller")
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", user):
            raise ConfigError("TEST_PG_ADMIN_USER must be a simple PostgreSQL identifier")
        if len(password) < 24 or any(ord(char) < 32 for char in password):
            raise ConfigError(
                "TEST_PG_ADMIN_PASSWORD must be a new secret of at least 24 characters"
            )
        return cls(
            projects=ids,
            host=host,
            port=port,
            user=user,
            password=password,
            instance_id=identity,
            psql=str(env.get("TEST_PG_PSQL_BIN") or "/usr/bin/psql"),
            memory_mb=positive_int(env.get("TEST_PG_MEMORY_MB") or 512, "TEST_PG_MEMORY_MB", 256),
        )


@dataclass(frozen=True)
class Settings:
    root: Path
    state_dir: Path
    workspace_dir: Path
    projects: dict[int, Project]
    gitlab_url: str = "https://gitlab.example.com"
    gitlab_token: str = field(default="", repr=False)
    webhook_secret: str = field(default="", repr=False)
    # Selected model-provider credential, declared only for log/report redaction.
    # The provider itself is supplied through the inherited OpenCode configuration.
    provider_secret: str = field(default="", repr=False)
    # Gateway API key passed only to the OpenCode subprocess for {env:MODEL_PROVIDER_API_KEY}.
    provider_api_key: str = field(default="", repr=False)
    user_id: int | None = None
    dry_run: bool = True
    model: str = "litellm/tencent-kimi-k3.1-pro"
    opencode_bin: str = "opencode"
    opencode_config: Path | None = None
    max_agents: int = 1
    min_available_mb: int = 4096
    agent_memory_mb: int = 4096
    check_memory_mb: int = 4096
    agent_runtime_seconds: int = 5400
    max_mr_attempts: int = 3
    vitest_workers: int = 1
    systemd_scope: str = "auto"
    host: str = "127.0.0.1"
    port: int = 5000
    max_body_bytes: int = 1024 * 1024
    log_max_bytes: int = 20 * 1024 * 1024
    log_retention_days: int = 14
    test_postgres: PostgresConfig | None = None
    monitoring_enabled: bool = False
    monitoring_port: int = 5001
    monitoring_origins: tuple[str, ...] = ()
    monitoring_private_origin: str = ""
    monitoring_frontend_dir: Path | None = None
    monitoring_dashboard_port: int = 5173
    receipt_retention_days: int = 30
    action_retention_days: int = 0
    report_retention_days: int = 0
    audit_retention_days: int = 30
    release_manifest_file: Path | None = None
    execution_runtime_file: Path | None = None
    manual_banter: bool = False
    review_remediation: bool = False
    compose_evidence_projects: frozenset[int] = frozenset()
    compose_minio_image: str = "elestio/minio:latest"
    compose_mailpit_image: str = "axllent/mailpit:v1.21.8"

    @property
    def db_path(self) -> Path:
        return self.state_dir / "autofix.sqlite3"

    @property
    def secrets(self) -> tuple[str, ...]:
        extra = (
            ("dev-bootstrap-token", "".join(("123456789", "!@#")))
            if self.compose_evidence_projects
            else ()
        )
        values = (
            self.gitlab_token,
            self.webhook_secret,
            self.provider_secret,
            self.provider_api_key,
            self.test_postgres.password if self.test_postgres else "",
            *extra,
        )
        return tuple(value for value in values if value)

    @classmethod
    def load(cls, root: Path, environ: dict | None = None) -> "Settings":
        root = root.expanduser().resolve()
        env = dict(dotenv_values(root / ".env", interpolate=False))
        env.update(os.environ if environ is None else environ)

        def get(key: str, default: str = "") -> str:
            return str(env.get(key) or default).strip()

        def integer(key: str, default: int, minimum: int = 1) -> int:
            return positive_int(get(key, str(default)), key, minimum)

        gitlab_url = get("GITLAB_URL", "https://gitlab.example.com").rstrip("/")
        if gitlab_url.endswith("/api/v4"):
            gitlab_url = gitlab_url.removesuffix("/api/v4")
        parsed = urlsplit(gitlab_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query:
            raise ConfigError("GITLAB_URL must be an HTTPS instance URL, without credentials")
        scope = get("SYSTEMD_SCOPE", "auto")
        if scope not in {"auto", "on", "off"}:
            raise ConfigError("SYSTEMD_SCOPE must be auto, on or off")
        user_id = get("GITLAB_USER_ID")
        state_default = str(Path.home() / ".local/state/gitlab-autofix")
        projects = load_projects(absolute_path(get("PROJECTS_FILE", "config/projects.toml"), root))
        max_agents = integer("MAX_AGENTS", 1)
        vitest_workers = integer("VITEST_WORKERS", 1)
        postgres = PostgresConfig.load(env, projects, max_agents)
        if postgres and postgres.projects and vitest_workers > 2:
            raise ConfigError("The PostgreSQL test pilot requires VITEST_WORKERS at most 2")
        frontend_dir = get("MONITORING_FRONTEND_DIR")
        audit_retention = integer("AUDIT_RETENTION_DAYS", 30, 30)
        if audit_retention >= 2**31:
            raise ConfigError("AUDIT_RETENTION_DAYS must be a bounded applicable audit policy")
        raw_evidence_projects = get("COMPOSE_EVIDENCE_PROJECT_IDS")
        evidence_projects = frozenset(
            positive_int(item.strip(), "COMPOSE_EVIDENCE_PROJECT_IDS")
            for item in raw_evidence_projects.split(",")
            if item.strip()
        )
        if evidence_projects - projects.keys():
            raise ConfigError("COMPOSE_EVIDENCE_PROJECT_IDS must be configured projects")
        return cls(
            root=root,
            state_dir=absolute_path(get("STATE_DIR", state_default), root),
            workspace_dir=absolute_path(get("WORKSPACE_DIR", "~/agent-workspaces"), root),
            projects=projects,
            gitlab_url=gitlab_url,
            gitlab_token=get("GITLAB_TOKEN"),
            webhook_secret=get("WEBHOOK_SECRET"),
            provider_secret=get("MODEL_PROVIDER_SECRET"),
            provider_api_key=get("MODEL_PROVIDER_API_KEY"),
            user_id=positive_int(user_id, "GITLAB_USER_ID") if user_id else None,
            dry_run=boolean(get("DRY_RUN", "true"), "DRY_RUN"),
            model=get("OPENCODE_MODEL", "litellm/tencent-kimi-k3.1-pro"),
            opencode_bin=get("OPENCODE_BIN", "opencode"),
            opencode_config=absolute_path(
                get("OPENCODE_CONFIG_FILE", "config/opencode.json"), root
            ),
            max_agents=max_agents,
            min_available_mb=integer("MIN_AVAILABLE_MB", 4096),
            agent_memory_mb=integer("AGENT_MEMORY_MB", 4096, 0),
            check_memory_mb=integer("CHECK_MEMORY_MB", 4096, 0),
            agent_runtime_seconds=integer("AGENT_RUNTIME_SECONDS", 5400),
            max_mr_attempts=integer("MAX_MR_ATTEMPTS", 3),
            vitest_workers=vitest_workers,
            systemd_scope=scope,
            host=get("HOST", "127.0.0.1"),
            port=integer("PORT", 5000),
            max_body_bytes=integer("MAX_BODY_BYTES", 1024 * 1024),
            log_max_bytes=integer("LOG_MAX_BYTES", 20 * 1024 * 1024),
            log_retention_days=integer("LOG_RETENTION_DAYS", 14),
            test_postgres=postgres,
            monitoring_enabled=boolean(get("MONITORING_ENABLED", "false"), "MONITORING_ENABLED"),
            monitoring_port=integer("MONITORING_PORT", 5001),
            monitoring_origins=tuple(
                part.strip() for part in get("MONITORING_ORIGINS").split(",") if part.strip()
            ),
            monitoring_private_origin=get("MONITORING_PRIVATE_ORIGIN"),
            # Preserve this path's symlinks/parent segments for fail-closed bundle validation.
            monitoring_frontend_dir=(root / Path(frontend_dir).expanduser())
            if frontend_dir
            else None,
            monitoring_dashboard_port=integer("MONITORING_DASHBOARD_PORT", 5173),
            receipt_retention_days=integer("RECEIPT_RETENTION_DAYS", 30),
            action_retention_days=integer("ACTION_RETENTION_DAYS", 0, 0),
            report_retention_days=integer("REPORT_RETENTION_DAYS", 0, 0),
            audit_retention_days=audit_retention,
            release_manifest_file=(root / Path(get("RELEASE_MANIFEST_FILE")).expanduser())
            if get("RELEASE_MANIFEST_FILE")
            else None,
            execution_runtime_file=(root / Path(get("EXECUTION_RUNTIME_FILE")).expanduser())
            if get("EXECUTION_RUNTIME_FILE")
            else None,
            manual_banter=boolean(get("MANUAL_BANTER_V1", "false"), "MANUAL_BANTER_V1"),
            review_remediation=boolean(get("REVIEW_REMEDIATION", "false"), "REVIEW_REMEDIATION"),
            compose_evidence_projects=evidence_projects,
            compose_minio_image=get("COMPOSE_MINIO_IMAGE", "elestio/minio:latest"),
            compose_mailpit_image=get("COMPOSE_MAILPIT_IMAGE", "axllent/mailpit:v1.21.8"),
        )

    def validate_monitoring(self):
        if (
            type(self.audit_retention_days) is not int
            or not 30 <= self.audit_retention_days < 2**31
        ):
            raise ConfigError("Audit retention must be a bounded policy of at least 30 days")
        if self.monitoring_frontend_dir is not None:
            if not self.monitoring_enabled:
                raise ConfigError("Dashboard serving requires MONITORING_ENABLED=true")
            if (
                not isinstance(self.monitoring_frontend_dir, Path)
                or not self.monitoring_frontend_dir.is_absolute()
                or ".." in self.monitoring_frontend_dir.parts
            ):
                raise ConfigError(
                    "MONITORING_FRONTEND_DIR must be absolute without parent traversal"
                )
            if (
                type(self.monitoring_dashboard_port) is not int
                or not 1 <= self.monitoring_dashboard_port <= 65535
                or self.monitoring_dashboard_port in (self.port, self.monitoring_port)
            ):
                raise ConfigError(
                    "MONITORING_DASHBOARD_PORT must be a valid separate loopback port"
                )
        if not self.monitoring_enabled:
            return
        if (
            type(self.monitoring_port) is not int
            or not 1 <= self.monitoring_port <= 65535
            or self.monitoring_port == self.port
        ):
            raise ConfigError("MONITORING_PORT must be a valid separate local port")
        if not self.monitoring_origins and not self.monitoring_private_origin:
            raise ConfigError("Enabled monitoring requires explicit MONITORING_ORIGINS")
        if self.monitoring_private_origin:
            try:
                private = urlsplit(self.monitoring_private_origin)
                private_port = private.port
            except ValueError as exc:
                raise ConfigError(
                    "MONITORING_PRIVATE_ORIGIN must be one exact HTTPS origin"
                ) from exc
            try:
                ip_address(private.hostname or "")
                private_is_ip = True
            except ValueError:
                private_is_ip = False
            canonical_private = f"https://{private.hostname}"
            if private_port is not None and private_port != 443:
                canonical_private += f":{private_port}"
            if (
                private.scheme != "https"
                or not private.hostname
                or "." not in private.hostname
                or private_is_ip
                or any(
                    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in private.hostname.split(".")
                )
                or private.hostname in {"127.0.0.1", "localhost", "::1"}
                or private.username
                or private.password
                or private.path
                or private.query
                or private.fragment
                or (private_port is not None and not 1 <= private_port <= 65535)
                or self.monitoring_private_origin != canonical_private
            ):
                raise ConfigError(
                    "MONITORING_PRIVATE_ORIGIN must be one exact private HTTPS origin"
                )
        for origin in self.monitoring_origins:
            try:
                parsed = urlsplit(origin)
                port = parsed.port
            except ValueError as exc:
                raise ConfigError(
                    "MONITORING_ORIGINS must contain exact local HTTP origins"
                ) from exc
            if (
                parsed.scheme != "http"
                or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or (port is not None and not 1 <= port <= 65535)
                or port == self.port
                or origin != f"http://{parsed.netloc}"
            ):
                raise ConfigError(
                    "MONITORING_ORIGINS must contain exact local HTTP origins on non-webhook ports"
                )

    def validate_service(self, *, offline: bool = False) -> None:
        if len(self.webhook_secret) < 32:
            raise ConfigError("Set WEBHOOK_SECRET to a random value of at least 32 characters")
        if offline and not self.dry_run:
            raise ConfigError("--offline requires DRY_RUN=true")
        if not offline and not self.gitlab_token:
            raise ConfigError("Set GITLAB_TOKEN to the app's dedicated GitLab token")

    def prepare_state(self) -> None:
        if self.state_dir.is_symlink() or (
            self.state_dir.exists() and self.state_dir.stat().st_uid != os.getuid()
        ):
            raise ConfigError("State preparation requires the existing local OS owner")
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_dir.chmod(0o700)
        for name in ("logs", "runtime", "reports", "monitoring-files"):
            path = self.state_dir / name
            path.mkdir(exist_ok=True, mode=0o700)
            path.chmod(0o700)
