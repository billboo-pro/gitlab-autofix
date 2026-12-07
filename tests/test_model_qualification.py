"""Qualification explicitly approves immutable per-job model selection, not old global-model evidence."""

import json

import pytest
from test_manual_banter_admission import manual_qualification_fixture, write_owned

from autofix.automation import AutomationError
from autofix.release_qualification import ManualBanterQualification


def test_single_model_readiness_cannot_approve_the_new_model_selection_capability(
    settings, tmp_path
):
    configuration, package, request = manual_qualification_fixture(settings, tmp_path)
    for name in ("ready", "reconciled"):
        path = configuration.state_dir / "readiness" / f"{name}.json"
        record = json.loads(path.read_text())
        record.pop("model_selection_policy", None)
        write_owned(path, record)

    with pytest.raises(AutomationError) as denied:
        ManualBanterQualification(configuration, package_dir=package).qualify(request)
    assert denied.value.code == "evidence_identity_mismatch"
