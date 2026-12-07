"""Model-selection schema compatibility through explicit upgrade and passive open."""

import pytest

from autofix.store import Store


def test_passive_open_refuses_damaged_job_model_schema_without_repairing_it(store):
    with store.transaction() as connection:
        connection.execute("ALTER TABLE job_model_selections DROP COLUMN definition")
    with pytest.raises(RuntimeError, match="schema|compatible|maintenance|preparation"):
        Store(store.path)
