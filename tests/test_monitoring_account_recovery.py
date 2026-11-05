import json

import pytest
from automation_helpers import historical_job

from autofix.browser_auth import BrowserAuthentication, digest
from autofix.cli import dispatch, parser
from autofix.monitoring_types import APIError
from autofix.security_audit import AuditError, SecurityAudit

PASSWORD = "owned-disposable-account-password"
REPLACEMENT = "replacement-disposable-account-password"


def sign_in(authentication, username, password=PASSWORD, audience="local"):
    bootstrap = authentication.session(audience=audience)
    return authentication.login(
        bootstrap.cookie, bootstrap.csrf_token, username, password, audience=audience
    )


def test_recovery_reenables_only_selected_identity_and_revokes_both_audiences(store):
    authentication = BrowserAuthentication(store)
    owner = authentication.provision("confidential-owner-name", PASSWORD)
    invitee = authentication.provision("confidential-invitee-name", PASSWORD)
    sessions = [
        sign_in(authentication, owner["username"], audience=audience)
        for audience in ("local", "https://owned.fixture.invalid")
    ]
    other = sign_in(authentication, invitee["username"])
    historical_job(store, iid=10)
    before = store.status()
    authentication.disable(owner["username"])

    assert authentication.recover_account(owner["username"], REPLACEMENT) == owner
    assert authentication.accounts() == [{**invitee, "enabled": True}, {**owner, "enabled": True}]
    for session in sessions:
        with pytest.raises(APIError) as revoked:
            authentication.require(session.cookie, audience=session.audience)
        assert revoked.value.code == "authentication_required"
    assert authentication.require(other.cookie).operator == invitee
    assert sign_in(authentication, owner["username"], REPLACEMENT).operator == owner
    with pytest.raises(APIError) as old_password:
        sign_in(authentication, owner["username"])
    assert old_password.value.code == "login_invalid"
    assert store.status() == before
    events = SecurityAudit(store).events()
    recovery = [event for event in events if event["kind"] == "account_recover"]
    assert len(recovery) == 1 and recovery[0]["resource_id"] == owner["id"]
    encoded = json.dumps(events)
    assert all(
        value not in encoded
        for value in (PASSWORD, REPLACEMENT, owner["username"], sessions[0].cookie)
    )


def test_owner_cli_recovery_requires_subject_and_hidden_matching_password_prompts(
    settings, store, monkeypatch, capsys
):
    authentication = BrowserAuthentication(store)
    owner = authentication.provision("owner", PASSWORD)
    authentication.disable("owner")
    entries = iter([REPLACEMENT, REPLACEMENT])
    prompts = []

    def hidden(prompt):
        prompts.append(prompt)
        return next(entries)

    monkeypatch.setattr("autofix.cli.getpass.getpass", hidden)
    dispatch(
        settings, parser().parse_args(["monitoring", "account-recover", "--username", "owner"])
    )
    assert len(prompts) == 2
    assert sign_in(authentication, "owner", REPLACEMENT).operator == owner
    output = capsys.readouterr().out
    assert "recovered" in output and PASSWORD not in output and REPLACEMENT not in output
    with pytest.raises(SystemExit):
        parser().parse_args(["monitoring", "account-recover"])
    with pytest.raises(SystemExit):
        parser().parse_args(
            ["monitoring", "account-recover", "--username", "owner", "--password", REPLACEMENT]
        )
    assert REPLACEMENT not in capsys.readouterr().err


@pytest.mark.parametrize(
    "subject,password,code",
    [
        (None, REPLACEMENT, "account_required"),
        ("missing", REPLACEMENT, "account_missing"),
        ("enabled", REPLACEMENT, "account_not_disabled"),
        ("owner", PASSWORD, "password_reused"),
        ("owner", "short", "password_invalid"),
    ],
)
def test_recovery_refuses_invalid_subject_or_password_without_changing_another_account(
    store, subject, password, code
):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("enabled", PASSWORD)
    other = sign_in(authentication, "enabled")
    authentication.disable("owner")
    before = authentication.accounts()
    with pytest.raises(APIError) as denied:
        authentication.recover_account(subject, password)
    assert denied.value.code == code
    assert authentication.accounts() == before
    assert authentication.require(other.cookie).operator == other.operator


def test_recovery_audit_failure_rolls_back_password_enablement_and_preserves_other_sessions(store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD)
    other = sign_in(authentication, "invitee")
    authentication.disable("owner")
    with store.transaction() as connection:
        connection.execute("""
            CREATE TRIGGER deny_recovery_audit BEFORE INSERT ON security_audit_events
            WHEN NEW.kind='account_recover' AND NEW.outcome='allowed'
            BEGIN SELECT RAISE(ABORT,'confidential-recovery-diagnostic'); END
        """)
    with pytest.raises(AuditError) as failed:
        authentication.recover_account("owner", REPLACEMENT)
    assert "confidential-recovery-diagnostic" not in str(failed.value)
    assert (
        next(account for account in authentication.accounts() if account["username"] == "owner")[
            "enabled"
        ]
        is False
    )
    with pytest.raises(APIError) as unchanged_password:
        authentication.recover_account("owner", PASSWORD)
    assert unchanged_password.value.code == "password_reused"
    assert authentication.require(other.cookie).operator == other.operator
    assert not any(
        event["kind"] == "account_recover" and event["outcome"] == "allowed"
        for event in SecurityAudit(store).events()
    )


def test_concurrent_selected_account_administration_wins_over_recovery_without_repinning(
    store, monkeypatch
):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.disable("owner")
    from autofix import browser_auth

    original = browser_auth.check_password_hash

    def intervening_administration(encoded, password):
        authentication.revoke_sessions("owner")
        return original(encoded, password)

    monkeypatch.setattr(browser_auth, "check_password_hash", intervening_administration)
    with pytest.raises(APIError) as changed:
        authentication.recover_account("owner", REPLACEMENT)
    assert changed.value.code == "account_changed"
    assert authentication.accounts()[0]["enabled"] is False


def test_account_recovery_requires_actual_os_owner_and_password_reset_stays_distinct(
    store, monkeypatch
):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.disable("owner")
    authentication.reset_password(REPLACEMENT, username="owner")
    assert authentication.accounts()[0]["enabled"] is False
    before = SecurityAudit(store).events()
    with monkeypatch.context() as changed:
        changed.setattr("autofix.browser_auth.os.getuid", lambda: store.path.stat().st_uid + 1)
        with pytest.raises(RuntimeError, match="owner"):
            authentication.recover_account("owner", "another-replacement-fixture-password")
    assert (
        authentication.accounts()[0]["enabled"] is False and SecurityAudit(store).events() == before
    )


def test_recovery_clears_only_selected_throttle_and_preserves_global_abuse_backstop(
    store, monkeypatch
):
    clock = [1793836800.0]
    monkeypatch.setattr("autofix.browser_auth.time.time", lambda: clock[0])
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD)
    other = sign_in(authentication, "invitee")
    authentication.disable("owner")
    with store.transaction() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO login_throttle VALUES (1,?,100,?)",
            (clock[0], clock[0] + 100),
        )
        connection.executemany(
            "INSERT OR REPLACE INTO account_login_throttle VALUES (?,?,5,?)",
            [
                (digest("owner"), clock[0], clock[0] + 500),
                (digest("invitee"), clock[0], clock[0] + 600),
            ],
        )
    authentication.recover_account("owner", REPLACEMENT)
    with pytest.raises(APIError) as globally_blocked:
        sign_in(authentication, "owner", REPLACEMENT)
    assert globally_blocked.value.code == "login_throttled"
    clock[0] += 101
    assert sign_in(authentication, "owner", REPLACEMENT).operator["username"] == "owner"
    with pytest.raises(APIError) as other_throttle:
        sign_in(authentication, "invitee")
    assert other_throttle.value.code == "login_throttled"
    assert authentication.require(other.cookie).operator == other.operator
