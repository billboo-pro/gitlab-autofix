"""Owned offline model metadata, never a real provider connection or inference adapter."""

from contextlib import contextmanager
from uuid import uuid4

from autofix.model_selection import ModelSelection, normalize_catalog

PACKAGE = "@opencode/ai/providers/openai-compatible"
KIMI_ID = "tencent-kimi-k3.1-pro"
MINIMAX_ID = "tencent-minimax-m3.1-flash"


def fixture_provider():
    return {
        "package": PACKAGE,
        "settings": {
            "baseURL": "https://proxy.example.invalid/v1",
            "apiKey": "{env:MODEL_PROVIDER_API_KEY}",
        },
        "models": {
            model: {"name": model, "limit": {"context": 1050000, "input": 1000000, "output": 32000}}
            for model in (KIMI_ID, MINIMAX_ID)
        },
    }


class FixtureCatalogSource:
    def __init__(self, *additional_models):
        self.additional_models = additional_models

    def read(self, config):
        return normalize_catalog(
            {
                "data": [
                    {
                        "id": model,
                        "modelID": model,
                        "providerID": "litellm",
                        "type": "chat",
                        "name": model,
                        "enabled": True,
                        "package": PACKAGE,
                        "settings": {"baseURL": "https://proxy.example.invalid/v1"},
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": 1050000, "input": 1000000, "output": 32000},
                        "cost": [],
                    }
                    for model in (
                        KIMI_ID,
                        MINIMAX_ID,
                        "fixture-alternative",
                        *self.additional_models,
                    )
                ]
            },
            config,
        )


def seed_model_catalog(store):
    models = ModelSelection(store)
    if not models.catalog()["items"]:
        models.refresh({"providers": {"litellm": fixture_provider()}}, FixtureCatalogSource())
    return models


@contextmanager
def fixture_model_job(store, event):
    """An actually queued/claimed fixture job with a durable model, finalized after its test."""
    from automation_helpers import active_store

    with active_store(store):
        assert store.enqueue(event, "model-fixture:" + uuid4().hex)
        job = store.claim()
        assert job is not None
        try:
            yield job
        finally:
            store.finish(job, "needs_human", {"reason": "Owned offline fixture only"})
