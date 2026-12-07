"""Backend-owned fixing-model catalog; never imports credentials or execution permissions."""

import copy
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

import requests

from autofix.models import FixingModel
from autofix.monitoring_types import APIError, timestamp
from autofix.workspaces import safe_environment

PROVIDER = "litellm"
PACKAGE = "@opencode/ai/providers/openai-compatible"
RESPONSES_PACKAGE = "@opencode/ai/providers/openai/responses"
MODEL_PACKAGES = frozenset({PACKAGE, RESPONSES_PACKAGE})
MAX_MODELS = 4096
DEFAULT_MODEL = "litellm/tencent-kimi-k3.1-pro"
SCHEMA = """
CREATE TABLE IF NOT EXISTS model_settings (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), default_model TEXT NOT NULL,
    revision INTEGER NOT NULL, updated REAL NOT NULL, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS model_catalog (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
    entries TEXT NOT NULL, provider_digest TEXT, observed REAL, refresh_error TEXT
);
CREATE TABLE IF NOT EXISTS job_model_selections (
    job_id INTEGER PRIMARY KEY, model TEXT, name TEXT, source TEXT NOT NULL,
    source_job_id INTEGER, selected REAL, catalog_revision INTEGER,
    provider_digest TEXT, definition TEXT NOT NULL
);
"""
COMPATIBILITY_FIELDS = {
    "reasoningField",
    "requireReasoning",
    "maxTokensField",
    "requireFinishReason",
    "requireAssistantAfterTool",
    "supportsPromptCacheKey",
    "streamUsage",
    "cacheFormat",
    "requireSignature",
    "supportsThinkingBlockBinding",
    "supportsEffortUpdates",
    "supportsSystemUpdates",
    "mediaInput",
}


def model_reference(value):
    """A case-sensitive catalog reference, not an arbitrary OpenCode selector/variant."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 512
        or not value.startswith(PROVIDER + "/")
        or not re.fullmatch(r"litellm/[A-Za-z0-9][A-Za-z0-9._:/-]*", value)
    ):
        raise APIError(422, "model_not_available", "Choose a cataloged LiteLLM fixing model.")
    return value


def provider_identity(config):
    """Identify the approved worker connection without including its credential."""
    provider = config.get("providers", {}).get(PROVIDER, {})
    settings = provider.get("settings", {})
    endpoint = settings.get("baseURL", "")
    parsed = urlsplit(endpoint)
    if (
        provider.get("package") != PACKAGE
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise APIError(
            503, "model_catalog_unavailable", "The approved worker provider is unavailable."
        )
    identity = {
        "package": PACKAGE,
        "baseURL": endpoint.rstrip("/"),
        "compatibility": provider.get("compatibility", {}),
    }
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def selection_policy(settings=None, *, worker_config=None):
    """Non-secret capability identity; the mutable default and catalog revision are excluded."""
    try:
        if worker_config is None:
            path = settings.opencode_config or settings.root / "config/opencode.json"
            worker_config = json.loads(path.read_text())
        digest = provider_identity(worker_config)
        compaction_model = worker_config.get("agents", {}).get("compaction", {}).get("model")
        model_reference(compaction_model)
        definition = (
            worker_config["providers"][PROVIDER]
            .get("models", {})
            .get(compaction_model.split("/", 1)[1])
        )
        if not isinstance(definition, dict):
            raise ValueError
        summary_controls = {
            key: definition[key]
            for key in ("modelID", "package", "capabilities", "limit", "cost")
            if key in definition
        }
        summary_digest = hashlib.sha256(
            json.dumps(summary_controls, sort_keys=True).encode()
        ).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, APIError):
        digest, compaction_model, summary_digest = None, None, None
    return {
        "format_version": 1,
        "provider": PROVIDER,
        "provider_digest": digest,
        "model_packages": sorted(MODEL_PACKAGES),
        "immutable_job_model": True,
        "compaction_selectable": False,
        "compaction_model": compaction_model,
        "compaction_definition_digest": summary_digest,
    }


def validate_selection_policy(policy):
    if (
        not isinstance(policy, dict)
        or set(policy)
        != {
            "format_version",
            "provider",
            "provider_digest",
            "model_packages",
            "immutable_job_model",
            "compaction_selectable",
            "compaction_model",
            "compaction_definition_digest",
        }
        or type(policy["format_version"]) is not int
        or policy["format_version"] != 1
        or policy["provider"] != PROVIDER
        or policy["model_packages"] != sorted(MODEL_PACKAGES)
        or policy["immutable_job_model"] is not True
        or policy["compaction_selectable"] is not False
        or any(
            not isinstance(policy[key], str) or not re.fullmatch(r"[a-f0-9]{64}", policy[key])
            for key in ("provider_digest", "compaction_definition_digest")
        )
    ):
        raise APIError(
            503,
            "model_catalog_unavailable",
            "Model-selection capability requires owner qualification.",
        )
    model_reference(policy["compaction_model"])


def _metadata_strings(value, depth=0):
    if depth > 16:
        raise ValueError
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _metadata_strings(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _metadata_strings(item, depth + 1)


def validate_definition(definition):
    """Validate and narrow model metadata; unknown options cannot become runtime config."""
    for value in _metadata_strings(definition):
        value.encode("utf-8")
        if "{env:" in value or "{file:" in value:
            raise ValueError
    if "modelID" in definition:
        model_reference(PROVIDER + "/" + definition["modelID"])
    if definition.get("package", PACKAGE) not in MODEL_PACKAGES:
        raise ValueError
    capabilities = definition.get("capabilities", {})
    if not isinstance(capabilities, dict):
        raise ValueError
    for key in ("input", "output", "freeform"):
        values = capabilities.get(key, [])
        if not isinstance(values, list) or any(
            not isinstance(v, str) or len(v) > 64 for v in values
        ):
            raise ValueError
    for key in ("tools", "temperature"):
        if key in capabilities and type(capabilities[key]) is not bool:
            raise ValueError
    definition["capabilities"] = {
        k: v
        for k, v in capabilities.items()
        if k in {"tools", "input", "output", "freeform", "temperature"}
    }
    limits = definition.get("limit", {})
    if not isinstance(limits, dict) or any(
        type(v) is not int or not 0 < v < 2**53 for v in limits.values()
    ):
        raise ValueError
    definition["limit"] = {k: v for k, v in limits.items() if k in {"context", "input", "output"}}
    costs = definition.get("cost", [])
    if isinstance(costs, dict):
        costs = [costs]
    if not isinstance(costs, list) or len(costs) > 16:
        raise ValueError
    safe_costs = []
    for cost in costs:
        if not isinstance(cost, dict) or not {"input", "output"} <= cost.keys():
            raise ValueError
        cache = cost.get("cache", {})
        if not isinstance(cache, dict) or any(
            type(v) not in {int, float} or not math.isfinite(v) or v < 0
            for v in (cost["input"], cost["output"], *cache.values())
        ):
            raise ValueError
        safe = {"input": cost["input"], "output": cost["output"]}
        if cache:
            safe["cache"] = {k: v for k, v in cache.items() if k in {"read", "write"}}
        if "tier" in cost:
            tier = cost["tier"]
            if (
                not isinstance(tier, dict)
                or tier.get("type") != "context"
                or type(tier.get("size")) is not int
                or tier["size"] < 1
            ):
                raise ValueError
            safe["tier"] = {"type": "context", "size": tier["size"]}
        safe_costs.append(safe)
    if costs:
        definition["cost"] = safe_costs
    else:
        definition.pop("cost", None)
    compatibility = definition.get("compatibility", {})
    if not isinstance(compatibility, dict) or any(
        type(v) not in {str, bool} for v in compatibility.values()
    ):
        raise ValueError
    definition["compatibility"] = {
        k: v for k, v in compatibility.items() if k in COMPATIBILITY_FIELDS
    }
    name = definition.get("name")
    if name is not None and (
        not isinstance(name, str) or not 1 <= len(name) <= 256 or any(ord(c) < 32 for c in name)
    ):
        raise ValueError


def normalize_catalog(payload, worker_config, *, secrets=()):
    """Normalize a complete OpenCode catalog into worker-portable, credential-free entries."""
    identity = provider_identity(worker_config)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > MAX_MODELS:
        raise APIError(503, "model_catalog_unavailable", "Model discovery returned invalid data.")
    provider = worker_config["providers"][PROVIDER]
    catalog = {}
    for row in rows:
        if not isinstance(row, dict):
            raise APIError(503, "model_catalog_unavailable", "Model discovery was incomplete.")
        if (
            row.get("providerID") != PROVIDER
            or row.get("type", "chat") != "chat"
            or row.get("enabled") is not True
        ):
            continue
        try:
            reference = model_reference(PROVIDER + "/" + str(row.get("id", "")))
        except APIError:
            raise APIError(
                503, "model_catalog_unavailable", "Model discovery contains invalid identifiers."
            ) from None
        if reference in catalog:
            raise APIError(503, "model_catalog_unavailable", "Model discovery contains duplicates.")
        definition = {
            key: copy.deepcopy(row[key])
            for key in ("modelID", "name", "capabilities", "limit", "cost", "compatibility")
            if key in row
        }
        override = provider.get("models", {}).get(row["id"], {})
        if reference == worker_config.get("agents", {}).get("compaction", {}).get("model"):
            # Summary-only capabilities belong to the existing summarizer, not
            # to a separately selected fixing run of the same upstream model.
            override = {}
        definition.update(
            {
                key: copy.deepcopy(override[key])
                for key in (
                    "modelID",
                    "name",
                    "capabilities",
                    "limit",
                    "cost",
                    "compatibility",
                    "disabled",
                )
                if key in override
            }
        )
        options = {**row.get("settings", {}), **override.get("settings", {})}
        safe_options = {
            key: options[key]
            for key in ("reasoningEffort", "temperature", "topP", "parallelToolCalls")
            if key in options and isinstance(options[key], (str, int, float, bool))
        }
        if safe_options:
            definition["settings"] = safe_options
        package = row.get("package", PACKAGE)
        if package in MODEL_PACKAGES:
            definition["package"] = package
            if package == RESPONSES_PACKAGE:
                definition.setdefault("settings", {})["compaction"] = {"type": "summary"}
        try:
            protected = tuple(
                value for value in secrets if isinstance(value, str) and len(value) >= 4
            )
            if any(
                secret in value
                for value in (reference, *_metadata_strings(definition))
                for secret in protected
            ):
                raise ValueError
            validate_definition(definition)
        except (ValueError, TypeError, APIError):
            raise APIError(
                503, "model_catalog_unavailable", "Model discovery contains invalid metadata."
            ) from None
        capabilities = definition.get("capabilities", {})
        endpoint = row.get("settings", {}).get("baseURL")
        reason = (
            "Model uses a different provider endpoint."
            if endpoint and endpoint.rstrip("/") != provider["settings"]["baseURL"].rstrip("/")
            else "Model requires an unsupported provider package."
            if package not in MODEL_PACKAGES
            else "Model does not support text and tool-based fixing."
            if capabilities.get("tools") is not True
            or "text" not in capabilities.get("input", [])
            or "text" not in capabilities.get("output", [])
            else "Model is disabled in the worker configuration."
            if definition.get("disabled") is True
            else None
        )
        catalog[reference] = {
            "model": reference,
            "name": definition.get("name") or row["id"],
            "available": reason is None,
            "reason": reason,
            "provider_digest": identity,
            "definition": definition,
        }
    if not catalog:
        raise APIError(
            503, "model_catalog_unavailable", "No LiteLLM fixing models were discovered."
        )
    return catalog


class OpenCodeCatalogSource:
    """Metadata-only CLI adapter; explicit --server prevents managed-server creation."""

    def __init__(self, settings, *, server, directory, execute=None, password=None):
        parsed = urlsplit(server)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise APIError(
                422, "model_catalog_unavailable", "Select an explicit local OpenCode server."
            )
        self.settings = settings
        self.server = server.rstrip("/")
        self.directory = Path(directory).resolve(strict=True)
        self.execute = execute or subprocess.run
        self._password = password

    @classmethod
    def from_service(cls, settings, *, server, directory, execute=None, **options):
        """Reuse native client credentials only for its exact configured running service."""
        source = cls(settings, server=server, directory=directory, execute=execute, **options)
        password = os.environ.get("OPENCODE_PASSWORD")
        if password:
            source._password = password
            return source
        try:
            options = dict(
                capture_output=True, text=True, timeout=10, check=False, env=safe_environment()
            )
            status = source.execute([settings.opencode_bin, "service", "status"], **options)
            if status.returncode or status.stdout.strip().rstrip("/") != source.server:
                raise ValueError
            location = source.execute(
                [settings.opencode_bin, "debug", "paths", "config"], **options
            )
            if location.returncode:
                raise ValueError
            path = Path(location.stdout.strip()) / "service.json"
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "r", encoding="utf-8") as credential:
                info = os.fstat(credential.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or info.st_size > 65536
                ):
                    raise ValueError
                data = json.load(credential)
            password = data.get("password")
            if not isinstance(password, str) or not 1 <= len(password) <= 4096:
                raise ValueError
        except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
            raise APIError(
                503,
                "model_catalog_unavailable",
                "Authenticate the CLI for the selected existing OpenCode server "
                "before refreshing models.",
            ) from None
        source._password = password
        return source

    def _get(self, path):
        command = [
            self.settings.opencode_bin,
            "api",
            "get",
            path,
            "--server",
            self.server,
            "--param",
            f"location[directory]={self.directory}",
        ]
        try:
            environment = safe_environment()
            if self._password:
                environment["OPENCODE_PASSWORD"] = self._password
            result = self.execute(
                command,
                cwd=self.directory,
                env=environment,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode or len(result.stdout.encode()) > 8 * 1024**2:
                raise ValueError
            return json.loads(result.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
            raise APIError(
                503, "model_catalog_unavailable", "OpenCode metadata discovery is unavailable."
            ) from None

    def read(self, worker_config):
        provider = self._get("/api/provider/litellm")
        data = provider.get("data") if isinstance(provider, dict) else None
        if not isinstance(data, dict) or data.get("id") != PROVIDER:
            raise APIError(503, "model_catalog_unavailable", "The source provider is unavailable.")
        if provider_identity({"providers": {PROVIDER: data}}) != provider_identity(worker_config):
            raise APIError(
                503, "model_catalog_unavailable", "The source and worker providers differ."
            )
        key = data.get("settings", {}).get("apiKey")
        secrets = (*self.settings.secrets, self._password)
        if isinstance(key, str) and not key.startswith("{env:"):
            secrets += (key,)
        return normalize_catalog(self._get("/api/model"), worker_config, secrets=secrets)


def _jsonc(text):
    """JSONC comments/trailing commas only; never evaluate substitutions or executable code."""
    cleaned = []
    index, quoted, escaped = 0, False, False
    while index < len(text):
        char = text[index]
        if quoted:
            cleaned.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            cleaned.append(char)
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
            continue
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                raise ValueError("Unterminated JSONC comment")
            cleaned.append(" ")
            index = end + 2
            continue
        else:
            cleaned.append(char)
        index += 1
    text = "".join(cleaned)
    cleaned = []
    quoted, escaped = False, False
    for index, char in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == ",":
            following = index + 1
            while following < len(text) and text[following].isspace():
                following += 1
            if following < len(text) and text[following] in "}]":
                cleaned.append(" ")
                continue
        cleaned.append(char)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSONC field")
            result[key] = value
        return result

    def invalid_constant(_value):
        raise ValueError("Invalid JSONC constant")

    return json.loads("".join(cleaned), object_pairs_hook=unique, parse_constant=invalid_constant)


class OpenCodeConfigCatalogSource:
    """Explicit owner-only import of configured model definitions, without server auth or I/O."""

    def __init__(self, path):
        self.path = Path(path).expanduser().absolute()

    def read(self, worker_config):
        try:
            descriptor = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "r", encoding="utf-8") as source:
                info = os.fstat(source.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o022
                ):
                    raise ValueError
                text = source.read(8 * 1024**2 + 1)
                if len(text.encode()) > 8 * 1024**2:
                    raise ValueError
                config = _jsonc(text)
            if provider_identity(config) != provider_identity(worker_config):
                raise ValueError
            provider = config["providers"][PROVIDER]
            if provider.get("activation") == "disabled" or provider.get("disabled"):
                raise ValueError
            definitions = provider.get("models")
            if not isinstance(definitions, dict):
                raise ValueError
            rows = []
            for model_id, definition in definitions.items():
                if not isinstance(definition, dict):
                    raise ValueError
                rows.append(
                    {
                        **definition,
                        "id": model_id,
                        "providerID": PROVIDER,
                        "modelID": definition.get("modelID", model_id),
                        "type": definition.get("type", "chat"),
                        "enabled": not definition.get("disabled", False),
                        "package": definition.get("package", provider.get("package")),
                        "settings": {
                            **provider.get("settings", {}),
                            **definition.get("settings", {}),
                        },
                    }
                )
            return normalize_catalog({"data": rows}, worker_config)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            UnicodeError,
            RecursionError,
        ):
            raise APIError(
                503,
                "model_catalog_unavailable",
                "The configured model inventory is invalid, unsafe, or differs from the worker.",
            ) from None


class OpenCodeHTTPModelSource(OpenCodeCatalogSource):
    """Authenticated V2 metadata adapter for CLI builds with incomplete raw-API auth support."""

    def __init__(self, settings, *, session_factory=None, **options):
        super().__init__(settings, **options)
        self.session_factory = session_factory or requests.Session

    def _get(self, path):
        session = self.session_factory()
        session.trust_env = False
        if self._password:
            session.auth = ("opencode", self._password)
        response = None
        try:
            deadline = time.monotonic() + 30
            response = session.get(
                self.server + path,
                params={"location[directory]": str(self.directory)},
                headers={"Accept": "application/json"},
                stream=True,
                timeout=(5, 10),
                allow_redirects=False,
                verify=True,
            )
            if response.status_code != 200:
                raise ValueError
            body = bytearray()
            while True:
                room = 8 * 1024**2 - len(body)
                if room <= 0 or time.monotonic() >= deadline:
                    raise ValueError
                chunk = response.raw.read(min(8192, room), decode_content=True)
                if not chunk:
                    break
                body.extend(chunk)
            return json.loads(body)
        except Exception:
            # Provider metadata/HTTP exceptions can contain credential-bearing
            # headers and URLs; never propagate them to the owner or dashboard.
            raise APIError(
                503, "model_catalog_unavailable", "Authenticated OpenCode metadata is unavailable."
            ) from None
        finally:
            if response is not None:
                response.close()
            session.close()


def install(connection):
    """Only the explicit stopped-owner schema upgrader installs model-selection state."""
    for statement in SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)
    connection.execute(
        "INSERT OR IGNORE INTO model_catalog(singleton,revision,entries) VALUES (1,0,'{}')"
    )


class ModelSelection:
    """Shared future-work preferences and the validated catalog in the operational Store."""

    def __init__(self, store):
        self.store = store

    def _catalog_row(self, connection):
        row = connection.execute("SELECT * FROM model_catalog WHERE singleton=1").fetchone()
        if row is None:
            raise APIError(
                503, "model_catalog_unavailable", "Model state requires offline preparation."
            )
        return row

    def catalog(self):
        with self.store.snapshot() as connection:
            row = self._catalog_row(connection)
            entries = json.loads(row["entries"])
        return {
            "items": [
                {key: entry[key] for key in ("model", "name", "available", "reason")}
                for _, entry in sorted(
                    entries.items(), key=lambda item: (item[1]["name"].lower(), item[0])
                )
            ],
            "revision": row["revision"],
            "availability": "cached"
            if entries and row["refresh_error"]
            else "available"
            if entries
            else "unavailable",
            "observed_at": timestamp(row["observed"]),
            "refresh_error": row["refresh_error"],
        }

    def get_settings(self, *, bootstrap=DEFAULT_MODEL, connection=None):
        if connection is None:
            with self.store.snapshot() as snapshot:
                return self.get_settings(bootstrap=bootstrap, connection=snapshot)
        row = connection.execute("SELECT * FROM model_settings WHERE singleton=1").fetchone()
        return {
            "default_model": row["default_model"] if row else model_reference(bootstrap),
            "revision": row["revision"] if row else 0,
            "updated_at": timestamp(row["updated"]) if row else None,
            "updated_by": json.loads(row["updated_by"]) if row and row["updated_by"] else None,
        }

    def refresh(self, worker_config, source, *, bootstrap=DEFAULT_MODEL):
        model_reference(bootstrap)
        try:
            identity = provider_identity(worker_config)
            entries = source.read(worker_config)
            if not isinstance(entries, dict) or not entries or len(entries) > MAX_MODELS:
                raise APIError(503, "model_catalog_unavailable", "Model discovery was incomplete.")
            for reference, entry in entries.items():
                model_reference(reference)
                if entry["model"] != reference or entry["provider_digest"] != identity:
                    raise APIError(
                        503, "model_catalog_unavailable", "Model discovery differs from the worker."
                    )
                validate_definition(entry["definition"])
            serialized = json.dumps(entries, sort_keys=True, allow_nan=False)
        except (
            APIError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ) as failure:
            error = (
                failure
                if isinstance(failure, APIError) and failure.status == 503
                else APIError(
                    503, "model_catalog_unavailable", "Model discovery was incomplete or invalid."
                )
            )
            with self.store.transaction() as connection:
                connection.execute(
                    "UPDATE model_catalog SET refresh_error=? WHERE singleton=1", (error.code,)
                )
            raise error from None
        with self.store.transaction() as connection:
            row = self._catalog_row(connection)
            connection.execute(
                "UPDATE model_catalog SET revision=?,entries=?,provider_digest=?,"
                "observed=?,refresh_error=NULL WHERE singleton=1",
                (row["revision"] + 1, serialized, identity, time.time()),
            )
            connection.execute(
                "INSERT OR IGNORE INTO model_settings"
                "(singleton,default_model,revision,updated) VALUES (1,?,1,?)",
                (bootstrap, time.time()),
            )
        return self.catalog()

    def _entry(self, connection, reference):
        reference = model_reference(reference)
        row = self._catalog_row(connection)
        entries = json.loads(row["entries"])
        if not entries:
            raise APIError(
                503, "model_catalog_unavailable", "Refresh the worker's fixing-model catalog first."
            )
        entry = entries.get(reference)
        if not entry or not entry["available"]:
            raise APIError(422, "model_not_available", "The selected fixing model is unavailable.")
        return entry, row["revision"]

    def require_provider(self, digest):
        with self.store.snapshot() as connection:
            row = self._catalog_row(connection)
            entries = json.loads(row["entries"])
            if row["provider_digest"] != digest or not any(
                entry.get("available") for entry in entries.values()
            ):
                raise APIError(
                    503,
                    "model_catalog_unavailable",
                    "Refresh a catalog matching the qualified worker provider.",
                )

    def set_default(self, model, revision, actor, *, connection=None):
        if connection is None:
            with self.store.transaction() as transaction:
                return self.set_default(model, revision, actor, connection=transaction)
        current = self.get_settings(connection=connection)
        if type(revision) is not int or revision != current["revision"]:
            raise APIError(
                409,
                "settings_revision_conflict",
                "The shared default changed; reload Settings before saving.",
            )
        self._entry(connection, model)
        if model == current["default_model"] and current["revision"]:
            return current
        connection.execute(
            "INSERT INTO model_settings(singleton,default_model,revision,updated,updated_by) "
            "VALUES (1,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET "
            "default_model=excluded.default_model,revision=excluded.revision,"
            "updated=excluded.updated,updated_by=excluded.updated_by",
            (model, revision + 1, time.time(), json.dumps(actor)),
        )
        return self.get_settings(connection=connection)

    def choose(self, connection, *, model=None, source_job_id=None, resource=None, replay=False):
        if source_job_id is not None:
            if model is not None:
                raise APIError(
                    409,
                    "job_model_locked",
                    "Continuations cannot override the original fixing model.",
                )
            row = connection.execute(
                "SELECT resource,status FROM jobs WHERE id=?", (source_job_id,)
            ).fetchone()
            if (
                row is None
                or row["resource"] != resource
                or row["status"] not in {"needs_human", "canceled"}
            ):
                raise APIError(
                    409,
                    "source_model_not_recorded",
                    "The preserved source job is unavailable for this resource.",
                )
            original = self.for_job(source_job_id, connection=connection)
            if original is None or original.model is None:
                if not replay:
                    raise APIError(
                        409,
                        "source_model_not_recorded",
                        "The original fixing model was not recorded; review the source job.",
                    )
                original = FixingModel(None, None, "inherited")
            elif not replay:
                entry, revision = self._entry(connection, original.model)
                if not original.definition:
                    # Legacy telemetry establishes the original model reference,
                    # not its old launch metadata. Bind a fresh validated snapshot
                    # of that same reference to the new continuation only.
                    original = replace(
                        original,
                        name=entry["name"],
                        catalog_revision=revision,
                        provider_digest=entry["provider_digest"],
                        definition_json=json.dumps(entry["definition"], sort_keys=True),
                    )
                policy = self.store.automation.model_selection_policy(connection=connection)
                if policy and original.provider_digest != policy["provider_digest"]:
                    raise APIError(
                        409,
                        "model_not_available",
                        "The source job belongs to a different qualified provider.",
                    )
            return replace(
                original, source="inherited", source_job_id=source_job_id, selected_at=time.time()
            )
        reference = (
            model
            if model is not None
            else self.get_settings(connection=connection)["default_model"]
        )
        entry, revision = self._entry(connection, reference)
        policy = self.store.automation.model_selection_policy(connection=connection)
        if policy and entry["provider_digest"] != policy["provider_digest"]:
            raise APIError(
                409,
                "model_not_available",
                "The catalog differs from the qualified worker provider.",
            )
        return FixingModel(
            model=reference,
            name=entry["name"],
            source="explicit" if model is not None else "default",
            selected_at=time.time(),
            catalog_revision=revision,
            provider_digest=entry["provider_digest"],
            definition_json=json.dumps(entry["definition"], sort_keys=True),
        )

    def bind(self, connection, job_id, selection):
        connection.execute(
            "INSERT INTO job_model_selections(job_id,model,name,source,source_job_id,"
            "selected,catalog_revision,provider_digest,definition) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                selection.model,
                selection.name,
                selection.source,
                selection.source_job_id,
                selection.selected_at,
                selection.catalog_revision,
                selection.provider_digest,
                selection.definition_json,
            ),
        )

    def for_job(self, job_id, *, connection=None):
        if connection is None:
            with self.store.snapshot() as snapshot:
                return self.for_job(job_id, connection=snapshot)
        row = connection.execute(
            "SELECT * FROM job_model_selections WHERE job_id=?", (job_id,)
        ).fetchone()
        if row is None:
            return self._legacy_model(job_id, connection)
        return FixingModel(
            model=row["model"],
            name=row["name"],
            source=row["source"],
            source_job_id=row["source_job_id"],
            selected_at=row["selected"],
            catalog_revision=row["catalog_revision"],
            provider_digest=row["provider_digest"],
            definition_json=row["definition"],
        )

    def _legacy_model(self, job_id, connection):
        current, seen, resource = job_id, set(), None
        while current not in seen and len(seen) < 32:
            seen.add(current)
            row = connection.execute(
                "SELECT resource,kind,result FROM jobs WHERE id=?", (current,)
            ).fetchone()
            if row is None or row["kind"] not in {"issue_fix", "mr_fix"}:
                return None
            if resource is None:
                resource = row["resource"]
            elif row["resource"] != resource:
                return None
            try:
                report = json.loads(row["result"] or "{}")
                if not isinstance(report, dict):
                    return None
                usage = report.get("usage")
                reference = usage.get("model") if isinstance(usage, dict) else None
                if reference is not None:
                    model_reference(reference)
                    return FixingModel(
                        reference,
                        None,
                        "observed",
                        source_job_id=current if current != job_id else None,
                    )
            except (ValueError, TypeError, APIError):
                return None
            source = report.get("replayed_from_job_id") or report.get("resumed_from_job_id")
            if type(source) is not int or source < 1:
                return None
            current = source
        return None

    def require_launch(self, job, worker_config):
        """Use only the immutable selection bound to this job and approved worker connection."""
        selected = job.model_selection
        with self.store.snapshot() as connection:
            recorded = self.for_job(job.id, connection=connection)
            if selected is None or selected.model is None or selected != recorded:
                raise APIError(
                    409, "job_model_locked", "The job has no matching recorded fixing model."
                )
            self._entry(connection, selected.model)
        if selected.provider_digest != provider_identity(worker_config):
            raise APIError(
                409, "model_not_available", "The approved worker provider changed; review the job."
            )
        policy = self.store.automation.model_selection_policy()
        if policy and policy != selection_policy(worker_config=worker_config):
            raise APIError(
                409,
                "model_not_available",
                "Qualified model or compaction controls changed; review the job.",
            )
        definition = selected.definition
        if not definition or set(definition) - {
            "modelID",
            "name",
            "capabilities",
            "limit",
            "cost",
            "compatibility",
            "disabled",
            "settings",
            "package",
        }:
            raise APIError(
                409,
                "source_model_not_recorded",
                "The job's fixing-model launch metadata is unavailable.",
            )
        try:
            validate_definition(copy.deepcopy(definition))
        except (TypeError, ValueError, APIError):
            raise APIError(
                409, "model_not_available", "The recorded fixing-model metadata is invalid."
            ) from None
        return selected
