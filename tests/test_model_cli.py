"""Owner-only model inventory refresh through the CLI adapter, without server/inference work."""

import json

from model_selection_helpers import FixtureCatalogSource

from autofix.cli import parser, refresh_models


def test_owner_cli_refresh_imports_a_complete_inventory_without_changing_default_or_admission(
    settings, store, tmp_path
):
    config = json.loads(settings.opencode_config.read_text())
    entries = FixtureCatalogSource("new-model").read(config)
    config["providers"]["litellm"]["models"] = {
        reference.split("/", 1)[1]: entry["definition"] for reference, entry in entries.items()
    }
    source = tmp_path / "complete-model-inventory.jsonc"
    source.write_text(json.dumps(config))
    before = store.model_selection.get_settings()
    args = parser().parse_args(["models", "refresh", "--config-source", str(source)])

    catalog = refresh_models(settings, store, args)

    assert "litellm/new-model" in {entry["model"] for entry in catalog["items"]}
    assert store.model_selection.get_settings() == before
    assert store.status()["jobs"] == [] and not store.automation.enabled()
    for forbidden in ("apiKey", "definition", "provider_digest", "MODEL_PROVIDER_API_KEY"):
        assert forbidden not in json.dumps(catalog)
