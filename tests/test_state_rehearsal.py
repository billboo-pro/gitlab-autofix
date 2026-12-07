import json
import sqlite3

import pytest
from automation_helpers import historical_job
from test_monitoring_storage import monitoring_v1_database
from werkzeug.security import generate_password_hash

from autofix.state_rehearsal import RehearsalError, StateRehearsal
from autofix.state_snapshot import StateSnapshot
from autofix.store import SCHEMA


def test_current_schema_rehearsal_preserves_jobs_budgets_and_claims_without_releasing_them(
    store, tmp_path
):
    job_id = historical_job(store, kind="mr_fix", iid=45, pipeline_id=900)
    with store.transaction() as connection:
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,?,1)", (job_id,))
    before = store.status()
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        inventory = rehearsal.inventory()
        assert inventory["jobs"]["queued"] == 1
        assert inventory["budget_records"] == inventory["pipeline_claims"] == 1
        result = rehearsal.upgrade()
        assert result["preserved"] is True
        assert result["schema"] == "schema:monitoring:4"
        assert store.status() == before
        assert snapshot.verify_original()


def test_legacy_account_sessions_and_principal_bindings_are_preserved_by_explicit_upgrade(
    settings, tmp_path
):
    monitoring_v1_database(settings.db_path)
    settings.db_path.chmod(0o600)
    (settings.state_dir / "service.lock").touch(mode=0o600)
    account_id = "00000000-0000-4000-8000-000000000001"
    password_hash = generate_password_hash("owned-fixture-password", method="scrypt:32768:8:1")
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute(
            "INSERT INTO dashboard_account VALUES (1,?,'confidential-owner-name',?,7)",
            (account_id, password_hash),
        )
        connection.execute(
            "INSERT INTO browser_sessions VALUES ('fixture-cookie-digest','fixture-csrf',?,7,1)",
            (account_id,),
        )
        connection.execute(
            "INSERT INTO operator_actions(id,kind,state,actor,requested,result,response_status) "
            "VALUES ('historic-action','start','pending',?,1,'{}',202)",
            (
                json.dumps(
                    {
                        "kind": "dashboard_operator",
                        "id": account_id,
                        "label": "confidential-owner-name",
                    }
                ),
            ),
        )
        connection.execute(
            "INSERT INTO control_requests VALUES ('fixture-key','fingerprint','historic-action','pending','{}',202)"
        )
    with StateSnapshot.capture(settings.db_path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        result = rehearsal.upgrade()
        assert result["preserved"] and result["legacy_mappings"]["dashboard_account"] == 1
        assert result["legacy_mappings"]["principal_bindings"] == 1
        assert rehearsal.inventory()["pending_actions"] == 1
        assert snapshot.verify_original()


def test_held_source_fallback_preserves_newer_effect_and_refuses_old_restore(store, tmp_path):
    historical_job(store, status="running")
    before = store.status()
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        assert rehearsal.upgrade()["preserved"]
        effect = rehearsal.commit_fixture_effect()
        fallback = rehearsal.held_fallback()
        assert fallback["state"] == "held" and fallback["effects_preserved"]
        assert fallback["execution_adapters_created"] is False
        assert rehearsal.effect_present(effect)
        with pytest.raises(RehearsalError) as refused:
            rehearsal.restore_before_effects()
        assert refused.value.code == "newer_effects_preserved"
        assert store.status() == before and snapshot.verify_original()


def test_failure_rollback_and_per_subject_proposals_do_not_apply_dispositions(store, tmp_path):
    queued = historical_job(store, iid=10)
    running = historical_job(store, iid=11, status="running")
    before = store.status()
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        proposals = rehearsal.dispositions()
        assert {item["id"]: item["decision"] for item in proposals} == {
            queued: "keep_held",
            running: "reconcile_individually",
        }
        rollback = rehearsal.failure_rollback()
        assert rollback["failure_observed"] and rollback["transaction_preserved"]
        assert rollback["backup_preserved"]
        assert store.status() == before and snapshot.verify_original()


def test_cleanup_removes_only_owned_transients_and_retains_baseline_raw_image_and_evidence(
    store, tmp_path
):
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        rehearsal.upgrade()
        removed = snapshot.cleanup_transients()
        assert removed == 2
        assert snapshot.baseline.exists() and (snapshot.root / "raw/autofix.sqlite3").exists()
        assert (snapshot.root / "snapshot.json").exists()
        assert not (snapshot.root / "upgrade").exists()
        assert snapshot.verify_original()


def test_legacy_execution_report_status_target_and_claim_mapping_is_explicit(settings, tmp_path):
    settings.db_path.touch(mode=0o600)
    (settings.state_dir / "service.lock").touch(mode=0o600)
    event = {
        "kind": "mr_fix",
        "project_id": 123,
        "iid": 45,
        "pipeline_id": 900,
        "sha": "",
        "branch": "",
        "pipeline_status": "",
    }
    with sqlite3.connect(settings.db_path) as connection:
        connection.executescript(SCHEMA)
        connection.execute(
            "INSERT INTO jobs(id,dedupe_key,resource,kind,event,status,created,result) "
            "VALUES (1,'historic-job','mr:123:45','mr_fix',?,'fixed',1,?)",
            (json.dumps(event), json.dumps({"mr_iid": 45, "retained": "private fixture evidence"})),
        )
        connection.execute("CREATE TABLE notifications(dedupe_key TEXT PRIMARY KEY,message TEXT)")
        connection.execute(
            "INSERT INTO notifications VALUES ('job:1',?)",
            (
                json.dumps(
                    {
                        "body": "Cause: historic cause\nChecks: unchecked old claim",
                        "url": "https://owned.fixture.invalid/mr/45",
                    }
                ),
            ),
        )
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
    with StateSnapshot.capture(settings.db_path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        result = rehearsal.upgrade()
        assert result["preserved"]
        assert result["legacy_mappings"]["execution_reports"] == 1
        assert result["legacy_mappings"]["historical_claims"] == 1
        assert result["legacy_mappings"]["legacy_targets"] == 1
        assert snapshot.verify_original()


@pytest.mark.parametrize("damage", ["budget", "claim", "job", "newer_effect"])
def test_unexplained_changes_and_untracked_effects_block_preservation_or_old_restore(
    store, tmp_path, damage
):
    job_id = historical_job(store, kind="mr_fix", iid=45, pipeline_id=900)
    with store.transaction() as connection:
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,?,1)", (job_id,))
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        rehearsal.upgrade()
        with sqlite3.connect(rehearsal.working) as copy:
            if damage == "budget":
                copy.execute("UPDATE attempts SET count=0")
            elif damage == "claim":
                copy.execute("UPDATE pipeline_claims SET job_id=999")
            elif damage == "job":
                copy.execute("DELETE FROM jobs")
            else:
                copy.execute("INSERT INTO meta VALUES ('owned-new-effect','committed')")
        with pytest.raises(RehearsalError):
            rehearsal.restore_before_effects()
        if damage != "newer_effect":
            with pytest.raises(RehearsalError):
                rehearsal.compare(rehearsal.working)
        assert snapshot.verify_original()


@pytest.mark.parametrize("damage", ["future_schema", "unknown_table"])
def test_unknown_schema_or_table_mapping_stops_before_upgrade_copy_mutation(
    store, tmp_path, damage
):
    with store.transaction() as connection:
        if damage == "future_schema":
            connection.execute("INSERT INTO meta VALUES ('schema:monitoring:99','complete')")
        else:
            connection.execute("CREATE TABLE unknown_owner_state(value TEXT)")
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        with pytest.raises(RehearsalError):
            rehearsal.upgrade()
        assert not (snapshot.root / "upgrade").exists()
        assert snapshot.verify_original()


def test_cleanup_refuses_unfamiliar_work_inside_a_clone_instead_of_deleting_it(store, tmp_path):
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        rehearsal.upgrade()
        owner_work = rehearsal.working.parent / "owner-work.txt"
        owner_work.touch(mode=0o600)
        owner_work.write_text("preserved unfamiliar work")
        from autofix.state_snapshot import SnapshotError

        with pytest.raises(SnapshotError) as refused:
            snapshot.cleanup_transients()
        assert refused.value.code == "cleanup_unknown_entry"
        assert owner_work.read_text() == "preserved unfamiliar work"
        assert snapshot.baseline.exists() and snapshot.verify_original()
