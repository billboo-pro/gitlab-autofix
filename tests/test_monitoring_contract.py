import subprocess
import sys
from pathlib import Path


def test_checked_in_monitoring_contract_schemas_and_examples_are_valid():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts/validate_monitoring_contract.py")],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "19 operations" in result.stdout
