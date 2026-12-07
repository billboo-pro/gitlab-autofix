"""Fixing-model selection through its public catalog and durable-state interfaces."""

import io
import json
from types import SimpleNamespace

import pytest
from automation_helpers import active_store, historical_job

from autofix.model_selection import (
    ModelSelection,
    OpenCodeCatalogSource,
    OpenCodeConfigCatalogSource,
    OpenCodeHTTPModelSource,
    normalize_catalog,
)
from autofix.models import Event, Job
from autofix.monitoring_types import APIError
from autofix.store import Store

KIMI = "litellm/tencent-kimi-k3.1-pro"
MINIMAX = "litellm/tencent-minimax-m3.1-flash"
PACKAGE = "@opencode/ai/providers/openai-compatible"


def worker_config():
    return {
        "providers": {
            "litellm": {
                "package": PACKAGE,
                "settings": {
                    "baseURL": "https://proxy.example.invalid/v1",
                    "apiKey": "{env:MODEL_PROVIDER_API_KEY}",
                },
                "models": {
                    "tencent-kimi-k3.1-pro": {"name": "Worker Kimi", "limit": {"input": 1000000}},
                    "tencent-minimax-m3.1-flash": {"name": "Worker compaction"},
                },
            }
        },
        "agents": {"compaction": {"model": MINIMAX}},
        "compaction": {"auto": True},
    }


def model_row(model_id, **overrides):
    return {
        "id": model_id,
        "providerID": "litellm",
        "modelID": model_id,
        "type": "chat",
        "name": model_id,
        "package": PACKAGE,
        "enabled": True,
        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
        "settings": {"baseURL": "https://proxy.example.invalid/v1", "apiKey": "never-export"},
        "limit": {"context": 128000, "output": 8000},
        "cost": [{"input": 2, "output": 4, "cache": {"read": 0.2, "write": 2.5}}],
        **overrides,
    }


def test_catalog_keeps_all_litellm_chat_aliases_without_importing_credentials():
    base = worker_config()
    before = json.dumps(base, sort_keys=True)
    payload = {"data": [model_row(f"alias-{number}") for number in range(31)]}
    payload["data"] += [
        model_row("older-version", status="deprecated"),
        model_row("other", providerID="openai"),
        model_row("image-only", type="image"),
        model_row("disabled", enabled=False),
    ]

    catalog = normalize_catalog(payload, base)

    assert set(catalog) == {f"litellm/alias-{number}" for number in range(31)} | {
        "litellm/older-version"
    }
    assert catalog["litellm/alias-0"]["definition"]["limit"] == {
        "context": 128000,
        "output": 8000,
    }
    assert "never-export" not in json.dumps(catalog)
    assert json.dumps(base, sort_keys=True) == before


def test_catalog_only_advertises_routes_portable_to_the_approved_worker_connection():
    rows = [
        model_row("good"),
        model_row("foreign-endpoint", settings={"baseURL": "https://elsewhere.invalid/v1"}),
        model_row("foreign-package", package="@opencode/ai/providers/anthropic"),
        model_row("no-tools", capabilities={"tools": False, "input": ["text"], "output": ["text"]}),
        model_row("tencent-kimi-k3.1-pro", name="Catalog Kimi", limit={"input": 50000}),
    ]

    catalog = normalize_catalog({"data": rows}, worker_config())

    assert catalog["litellm/good"]["available"] is True
    for reference in ("foreign-endpoint", "foreign-package", "no-tools"):
        assert catalog[f"litellm/{reference}"]["available"] is False
        assert catalog[f"litellm/{reference}"]["reason"]
    assert catalog[KIMI]["name"] == "Worker Kimi"
    assert catalog[KIMI]["definition"]["limit"]["input"] == 1000000


def test_catalog_does_not_copy_arbitrary_model_options_from_source_or_worker_overrides():
    base = worker_config()
    base["providers"]["litellm"]["models"]["tencent-kimi-k3.1-pro"].update(
        {
            "settings": {"apiKey": "worker-secret", "reasoningEffort": "high"},
            "headers": {"Authorization": "worker-secret"},
            "body": {"tools": "unexpected-tools"},
        }
    )
    row = model_row(
        "tencent-kimi-k3.1-pro",
        headers={"Authorization": "source-secret"},
        body={"messages": "unexpected-prompt"},
    )

    catalog = normalize_catalog({"data": [row]}, base)

    definition = catalog[KIMI]["definition"]
    assert definition["settings"] == {"reasoningEffort": "high"}
    assert "headers" not in definition and "body" not in definition
    serialized = json.dumps(catalog)
    for forbidden in (
        "worker-secret",
        "source-secret",
        "never-export",
        "unexpected-tools",
        "unexpected-prompt",
    ):
        assert forbidden not in serialized


@pytest.mark.parametrize(
    "payload",
    [
        {"data": []},
        {"data": [model_row("duplicate"), model_row("duplicate")]},
        {"data": [model_row("bad", limit={"context": -1})]},
        {"data": [model_row("bad", capabilities="secret-invalid-shape")]},
        {"data": [model_row("bad", cost=[{"input": float("nan"), "output": 1}])]},
        {"data": [model_row("bad", modelID="unexpected#variant")]},
    ],
)
def test_invalid_discovery_is_rejected_without_exposing_its_payload(payload):
    with pytest.raises(APIError) as failure:
        normalize_catalog(payload, worker_config())
    assert failure.value.status == 503
    assert failure.value.code == "model_catalog_unavailable"
    assert "secret-invalid-shape" not in str(failure.value)


def test_discovery_reads_only_model_and_provider_metadata_from_an_explicit_existing_server(
    settings,
):
    calls = []

    def execute(command, **kwargs):
        calls.append((command, kwargs))
        data = (
            {"data": [model_row("fixture-model")]}
            if "/api/model" in command
            else {"data": {"id": "litellm", **worker_config()["providers"]["litellm"]}}
        )
        return SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr="")

    source = OpenCodeCatalogSource(
        settings, server="http://127.0.0.1:4096", directory=settings.root, execute=execute
    )
    catalog = source.read(worker_config())

    assert list(catalog) == ["litellm/fixture-model"]
    assert len(calls) == 2
    for command, kwargs in calls:
        assert command[1:3] == ["api", "get"]
        assert command[command.index("--server") + 1] == "http://127.0.0.1:4096"
        assert "--standalone" not in command and "run" not in command
        assert kwargs["timeout"] == 30
        assert "MODEL_PROVIDER_API_KEY" not in kwargs["env"]


def catalog_source(*model_ids):
    return SimpleNamespace(
        read=lambda config: normalize_catalog({"data": [model_row(m) for m in model_ids]}, config)
    )


def test_shared_default_is_revision_checked_and_survives_reopening_the_database(store):
    models = ModelSelection(store)
    models.refresh(worker_config(), catalog_source("tencent-kimi-k3.1-pro", "alternative"))
    initial = models.get_settings()
    assert initial["default_model"] == KIMI

    saved = models.set_default(
        "litellm/alternative", initial["revision"], {"kind": "local_cli", "id": "1"}
    )

    assert saved["default_model"] == "litellm/alternative"
    assert (
        ModelSelection(Store(store.path)).get_settings()["default_model"] == "litellm/alternative"
    )
    with pytest.raises(APIError) as conflict:
        models.set_default(KIMI, initial["revision"], {"kind": "local_cli", "id": "2"})
    assert conflict.value.code == "settings_revision_conflict"
    assert models.get_settings()["default_model"] == "litellm/alternative"


def test_queue_binds_its_default_model_before_a_later_default_change(store):
    models = ModelSelection(store)
    models.refresh(worker_config(), catalog_source("tencent-kimi-k3.1-pro", "alternative"))
    with active_store(store):
        assert store.enqueue(Event("issue_fix", 123, 10), "first-job")
        models.set_default(
            "litellm/alternative",
            models.get_settings()["revision"],
            {"kind": "local_cli", "id": "1"},
        )
        job = store.claim()

        assert job.model_selection.model == KIMI
        assert job.model_selection.source == "default"
        assert job.model_selection.definition["name"] == "Worker Kimi"
        assert models.for_job(job.id).model == KIMI

    assert ModelSelection(Store(store.path)).for_job(job.id).model == KIMI


def test_continuation_generations_inherit_the_original_model_instead_of_the_new_default(store):
    models = ModelSelection(store)
    models.refresh(worker_config(), catalog_source("tencent-kimi-k3.1-pro", "alternative"))
    models.set_default(
        "litellm/alternative", models.get_settings()["revision"], {"kind": "local_cli", "id": "1"}
    )
    with active_store(store):
        store.enqueue(Event("issue_fix", 123, 10), "original")
        original = store.claim()
        store.finish(original, "needs_human", {"reason": "Preserved fixture work"})
        models.set_default(
            KIMI, models.get_settings()["revision"], {"kind": "local_cli", "id": "1"}
        )
        previous = original
        for number in range(2):
            store.enqueue(
                Event("issue_fix", 123, 10, resume_from_job_id=previous.id), f"resume-{number}"
            )
            continued = store.claim()
            assert continued.model_selection.model == "litellm/alternative"
            assert continued.model_selection.source == "inherited"
            assert continued.model_selection.source_job_id == previous.id
            assert continued.model_selection.definition == original.model_selection.definition
            store.finish(continued, "needs_human", {"reason": "Further preserved fixture work"})
            previous = continued


def test_owner_config_import_reads_jsonc_inventory_without_importing_provider_credentials(tmp_path):
    config = worker_config()
    config["providers"]["litellm"]["models"] = {
        model: {
            key: value
            for key, value in model_row(model).items()
            if key not in {"id", "providerID", "enabled"}
        }
        for model in ("tencent-kimi-k3.1-pro", "tencent-minimax-m3.1-flash", "alias")
    }
    config["providers"]["litellm"]["models"]["alias"]["name"] = "Alias // not a comment"
    source_file = tmp_path / "opencode.jsonc"
    contents = json.dumps(config, indent=2)
    source_file.write_text("/* Owner metadata */\n" + contents[:-1] + ",\n}\n")

    catalog = OpenCodeConfigCatalogSource(source_file).read(worker_config())

    assert set(catalog) == {KIMI, MINIMAX, "litellm/alias"}
    assert catalog["litellm/alias"]["name"] == "Alias // not a comment"
    assert all(entry["available"] for entry in catalog.values())
    assert "never-export" not in json.dumps(catalog)
    assert "MODEL_PROVIDER_API_KEY" not in json.dumps(catalog)


def test_managed_catalog_discovery_reuses_only_the_matching_service_credential_in_environment(
    settings, tmp_path
):
    password = "fixture-catalog-password-only"
    registry = tmp_path / "client-config"
    registry.mkdir()
    credential_file = registry / "service.json"
    credential_file.write_text(json.dumps({"password": password}))
    credential_file.chmod(0o600)
    calls = []

    def execute(command, **kwargs):
        calls.append((command, kwargs))
        if command[1:3] == ["service", "status"]:
            output = "http://127.0.0.1:4096\n"
        elif command[1:3] == ["debug", "paths"]:
            output = str(registry) + "\n"
        elif "/api/model" in command:
            output = json.dumps({"data": [model_row("fixture-model")]})
        else:
            output = json.dumps(
                {"data": {"id": "litellm", **worker_config()["providers"]["litellm"]}}
            )
        return SimpleNamespace(returncode=0, stdout=output, stderr="")

    source = OpenCodeCatalogSource.from_service(
        settings, server="http://127.0.0.1:4096", directory=settings.root, execute=execute
    )
    assert "litellm/fixture-model" in source.read(worker_config())
    api_calls = [(command, kwargs) for command, kwargs in calls if command[1:3] == ["api", "get"]]
    assert len(api_calls) == 2
    for command, kwargs in api_calls:
        assert kwargs["env"]["OPENCODE_PASSWORD"] == password
        assert password not in " ".join(command)
        assert "MODEL_PROVIDER_API_KEY" not in kwargs["env"]
    with pytest.raises(APIError):
        OpenCodeCatalogSource.from_service(
            settings, server="http://127.0.0.1:9999", directory=settings.root, execute=execute
        )


def test_authenticated_http_catalog_adapter_uses_only_bounded_metadata_gets(settings):
    calls = []

    class Session:
        trust_env = True
        auth = None

        def get(self, url, **kwargs):
            calls.append((url, kwargs, self.auth, self.trust_env))
            data = (
                {"data": [model_row("fixture-model")]}
                if url.endswith("/api/model")
                else {"data": {"id": "litellm", **worker_config()["providers"]["litellm"]}}
            )
            body = io.BytesIO(json.dumps(data).encode())
            return SimpleNamespace(
                status_code=200,
                raw=SimpleNamespace(read=lambda size, decode_content=True: body.read(size)),
                close=lambda: None,
            )

        def close(self):
            pass

    source = OpenCodeHTTPModelSource(
        settings,
        server="http://127.0.0.1:4096",
        directory=settings.root,
        password="fixture-catalog-password-only",
        session_factory=Session,
    )
    assert "litellm/fixture-model" in source.read(worker_config())
    assert len(calls) == 2
    for url, kwargs, auth, trust_env in calls:
        assert url in {
            "http://127.0.0.1:4096/api/model",
            "http://127.0.0.1:4096/api/provider/litellm",
        }
        assert auth == ("opencode", "fixture-catalog-password-only")
        assert trust_env is False
        assert kwargs["params"] == {"location[directory]": str(settings.root)}
        assert kwargs["stream"] is True and kwargs["allow_redirects"] is False


def test_catalog_preserves_the_approved_responses_protocol_but_keeps_summary_compaction():
    catalog = normalize_catalog(
        {"data": [model_row("responses-model", package="@opencode/ai/providers/openai/responses")]},
        worker_config(),
    )
    entry = catalog["litellm/responses-model"]
    assert entry["available"] is True
    assert entry["definition"]["package"] == "@opencode/ai/providers/openai/responses"
    assert entry["definition"]["settings"]["compaction"] == {"type": "summary"}


def test_fixing_metadata_for_the_summarizer_does_not_inherit_its_summary_only_tool_restriction():
    config = worker_config()
    before = json.dumps(config, sort_keys=True)
    config["providers"]["litellm"]["models"]["tencent-minimax-m3.1-flash"]["capabilities"] = {
        "tools": False,
        "input": ["text"],
        "output": ["text"],
    }
    before = json.dumps(config, sort_keys=True)
    catalog = normalize_catalog({"data": [model_row("tencent-minimax-m3.1-flash")]}, config)
    assert catalog[MINIMAX]["available"] is True
    assert catalog[MINIMAX]["definition"]["capabilities"]["tools"] is True
    assert json.dumps(config, sort_keys=True) == before


@pytest.mark.parametrize(
    "row",
    [
        model_row("unsafe", name="{file:/private/credentials}"),
        model_row("unsafe", compatibility={"reasoningField": "{env:MODEL_PROVIDER_API_KEY}"}),
    ],
)
def test_catalog_metadata_cannot_inject_configuration_variable_or_file_substitutions(row):
    with pytest.raises(APIError) as denied:
        normalize_catalog({"data": [row]}, worker_config())
    assert denied.value.code == "model_catalog_unavailable"
    assert "/private/credentials" not in str(denied.value)


def test_catalog_rejects_known_credentials_embedded_in_display_metadata_without_echoing_them():
    secret = "fixture-protected-provider-key"
    with pytest.raises(APIError) as denied:
        normalize_catalog(
            {"data": [model_row("unsafe", name="Model " + secret)]},
            worker_config(),
            secrets=(secret,),
        )
    assert denied.value.code == "model_catalog_unavailable"
    assert secret not in str(denied.value)


def test_legacy_observed_model_is_not_replaced_by_the_default_or_given_a_fake_selection_time(store):
    models = ModelSelection(store)
    source_id = historical_job(store, iid=10)
    store.finish(
        Job(source_id, "historical", Event("issue_fix", 123, 10)),
        "needs_human",
        {"usage": {"model": "litellm/fixture-alternative"}},
    )
    recorded = models.for_job(source_id)
    assert recorded.model == "litellm/fixture-alternative"
    assert recorded.source == "observed" and recorded.selected_at is None
    unknown_id = historical_job(store, iid=11, status="needs_human")
    assert models.for_job(unknown_id) is None
    with active_store(store):
        store.enqueue(
            Event("issue_fix", 123, 10, resume_from_job_id=source_id), "legacy-continuation"
        )
        job = store.claim()
        assert job.model_selection.model == "litellm/fixture-alternative"
        assert job.model_selection.provider_digest
        assert job.model_selection.definition["modelID"] == "fixture-alternative"


def test_failed_incomplete_refresh_retains_the_last_complete_catalog_and_default(store):
    models = ModelSelection(store)
    before = models.catalog()
    preferences = models.get_settings()
    incomplete = SimpleNamespace(
        read=lambda config: {"litellm/broken": {"model": "litellm/broken"}}
    )
    with pytest.raises(APIError) as failed:
        models.refresh(worker_config(), incomplete)
    assert failed.value.code == "model_catalog_unavailable"
    after = models.catalog()
    assert after["items"] == before["items"] and after["revision"] == before["revision"]
    assert after["availability"] == "cached"
    assert models.get_settings() == preferences
