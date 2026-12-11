"""Offline tests for the Compose Level-5 evidence lease, lock queue, and MR upload table."""

import json
import struct
import threading
import time
import zlib
from dataclasses import replace
from types import SimpleNamespace

import pytest
import requests

from autofix.config import ConfigError, Settings
from autofix.evidence_pack import EvidenceLease, EvidencePackError
from autofix.evidence_runner import (
    _acquire_lock,
    _assert_compose_files_clean,
    _release_lock,
    _write_override,
)
from autofix.gitlab import GitLab, GitLabError
from autofix.models import AgentResult
from autofix.publication import format_mr_description
from autofix.runner import Runner
from autofix.workspaces import git, safe_environment


def _make_png(width: int, height: int, *, card: bool = True, dot: bool = False) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    bg = bytes((240, 243, 247))
    fg = bytes((255, 255, 255))
    accent = bytes((24, 34, 48))
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter None
        if card and height // 4 <= y < (3 * height) // 4:
            left = width // 4
            mid = width // 2
            right = width - left - mid
            rows.extend(bg * left)
            rows.extend(fg * mid)
            rows.extend(bg * right)
        elif dot and abs(y - height // 2) <= 2:
            left = width // 2 - 2
            rows.extend(bg * left)
            rows.extend(accent * 4)
            rows.extend(bg * (width - left - 4))
        else:
            rows.extend(bg * width)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )


VALID_PNG = _make_png(400, 240, card=True)
BLANK_PNG = _make_png(400, 240, card=False)
LOADING_DOT_PNG = _make_png(400, 240, card=False, dot=True)
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
VALID_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 32
VALID_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16
MARKER_A = "autofix-" + "1" * 32
MARKER_B = "autofix-" + "2" * 32


def test_evidence_lease_is_opt_in_and_cleans_up_when_unused(git_repo, tmp_path):
    repo_path, _ = git_repo
    lease = EvidenceLease(marker=MARKER_A, temp_root=tmp_path)
    instructions = lease.prepare(repo_path)

    assert "ONLY when the issue or review findings involve UI" in instructions
    assert lease.helper_path is not None and lease.helper_path.is_file()
    assert lease.collect() is None

    lease.close()
    assert not lease.helper_path.exists()
    assert not lease.root.exists()


def test_evidence_lease_validates_manifest_and_media_headers(git_repo, tmp_path):
    repo_path, _ = git_repo
    lease = EvidenceLease(marker=MARKER_A, temp_root=tmp_path)
    lease.prepare(repo_path)
    try:
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(VALID_PNG)
        (lease.artifacts_dir / "main-flow.mp4").write_bytes(VALID_MP4)
        (lease.artifacts_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "seed": "s8",
                    "claims": [
                        {
                            "claim": "Drawn sub-tabs render at desktop",
                            "result": "PASS",
                            "level": "5",
                            "record": "19 focused editor tests green",
                            "files": ["audit-desktop-light.png", "main-flow.mp4"],
                        }
                    ],
                }
            )
        )
        pack = lease.collect()
        assert pack is not None
        assert pack.seed == "s8"
        assert len(pack.claims) == 1
        assert set(pack.files) == {"audit-desktop-light.png", "main-flow.mp4"}

        # Corrupt PNG magic bytes must fail closed
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(b"not-a-png")
        with pytest.raises(EvidencePackError, match="not a valid PNG"):
            lease.collect()

        # Tiny 1x1 PNG stub must fail closed
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(TINY_PNG)
        with pytest.raises(EvidencePackError, match="too small"):
            lease.collect()

        # Blank solid-grey PNG must fail closed
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(BLANK_PNG)
        with pytest.raises(EvidencePackError, match="blank or unrendered"):
            lease.collect()

        # Solid-grey PNG with only a tiny centered loading dot must fail closed
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(LOADING_DOT_PNG)
        with pytest.raises(EvidencePackError, match="blank or unrendered"):
            lease.collect()

        # Restore valid PNG before path-traversal check
        (lease.artifacts_dir / "audit-desktop-light.png").write_bytes(VALID_PNG)

        # Path traversal filename must fail closed
        (lease.artifacts_dir / "manifest.json").write_text(
            json.dumps({"claims": [{"claim": "escape", "files": ["../secret.png"]}]})
        )
        with pytest.raises(EvidencePackError, match="Unsupported evidence file name"):
            lease.collect()
    finally:
        lease.close()


def test_global_evidence_lock_serializes_concurrent_slots_and_updates_status(tmp_path):
    lock_path = tmp_path / "evidence-stack.lock"
    status_path = tmp_path / "evidence-stack-status.json"
    order = []

    handle_1 = _acquire_lock(lock_path, status_path, MARKER_A, timeout=5)
    assert json.loads(status_path.read_text())["status"] == "occupied"
    order.append("slot1-acquired")

    def slot2():
        h2 = _acquire_lock(lock_path, status_path, MARKER_B, timeout=5)
        try:
            order.append("slot2-acquired")
            assert json.loads(status_path.read_text())["marker"] == MARKER_B
        finally:
            _release_lock(h2, status_path)
            order.append("slot2-released")

    thread = threading.Thread(target=slot2)
    thread.start()
    time.sleep(0.25)
    assert order == ["slot1-acquired"]
    _release_lock(handle_1, status_path)
    order.append("slot1-released")
    thread.join(timeout=5)

    assert order.index("slot1-released") < order.index("slot2-acquired")
    assert json.loads(status_path.read_text())["status"] == "open"


def test_compose_override_keeps_git_compose_files_clean_and_supports_offline_fallback(
    git_repo, tmp_path
):
    repo_path, _ = git_repo
    env = safe_environment()
    (repo_path / "docker-compose.yml").write_text("services:\n  api: {}\n")
    (repo_path / "docker-compose.prod.yml").write_text("services:\n  api: {}\n")
    git(repo_path, "add", "docker-compose.yml", "docker-compose.prod.yml", env=env)
    git(repo_path, "commit", "-m", "chore: baseline compose files", env=env)

    _assert_compose_files_clean(repo_path)

    override = tmp_path / "override.yml"
    _write_override(
        override,
        api_port=43123,
        minio_image="elestio/minio:latest",
        mailpit_image="axllent/mailpit:v1.21.8",
    )
    text = override.read_text()
    assert "127.0.0.1:43123:3000" in text
    assert 'WEB_BASE_URL: "http://127.0.0.1:43123"' in text
    assert "elestio/minio:latest" in text
    assert "axllent/mailpit:v1.21.8" in text

    _write_override(
        override,
        api_port=43123,
        minio_image="elestio/minio:latest",
        mailpit_image="axllent/mailpit:v1.21.8",
        host_dist_workspace=repo_path,
    )
    fallback_text = override.read_text()
    assert 'image: "banter-api:latest"' in fallback_text
    assert "/app/apps/web/dist:ro" in fallback_text
    _assert_compose_files_clean(repo_path)

    # Dirtying docker-compose.yml in git must be rejected
    (repo_path / "docker-compose.yml").write_text("services:\n  api: {image: mutated}\n")
    with pytest.raises(RuntimeError, match="must remain unmodified"):
        _assert_compose_files_clean(repo_path)


def test_gitlab_upload_and_mr_description_render_mr1480_evidence_table(
    git_repo, tmp_path, monkeypatch
):
    repo_path, _ = git_repo
    lease = EvidenceLease(marker=MARKER_A, temp_root=tmp_path)
    lease.prepare(repo_path)
    try:
        png_path = lease.artifacts_dir / "ar-audit-desktop-light.png"
        webm_path = lease.artifacts_dir / "ar-main-flow.webm"
        png_path.write_bytes(VALID_PNG)
        webm_path.write_bytes(VALID_WEBM)
        (lease.artifacts_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "seed": "S8 seed",
                    "claims": [
                        {
                            "claim": "Drawn sub-tabs | desktop",
                            "result": "PASS",
                            "level": "5",
                            "record": "actor password 123456789!@# in /home/hrywi/private",
                            "files": ["ar-audit-desktop-light.png"],
                        },
                        {
                            "claim": "Main interaction flow",
                            "result": "PASS",
                            "level": "5",
                            "record": "6.2 s, no credentials in frame",
                            "files": ["ar-main-flow.webm"],
                        },
                    ],
                }
            )
        )
        pack = lease.collect()
        assert pack is not None

        uploads_seen = []

        def fake_post(session, url, **kwargs):
            assert session.adapters["https://"].max_retries.total == 0
            assert kwargs["allow_redirects"] is False
            fname, _content, mime = kwargs["files"]["file"]
            uploads_seen.append((url, fname, mime))
            return SimpleNamespace(
                status_code=201,
                json=lambda: {
                    "url": f"/uploads/hash-{len(uploads_seen)}/{fname}",
                    "markdown": f"![{fname}](/uploads/hash-{len(uploads_seen)}/{fname})",
                },
            )

        monkeypatch.setattr(requests.Session, "post", fake_post)
        api = GitLab("https://gitlab.example.invalid", "fixture-token")
        uploaded = {
            fname: api.upload_project_file(7718, fpath) for fname, fpath in pack.files.items()
        }
        assert len(uploads_seen) == 2

        bad_file = tmp_path / "bad.png"
        bad_file.write_bytes(b"not-png")
        with pytest.raises(GitLabError, match="PNG"):
            api.upload_project_file(7718, bad_file)

        desc = format_mr_description(
            issue_iid=2389,
            candidate="f8b9dca820000000000000000000000000000000",
            branch="fix/issue-2389",
            claim=AgentResult(
                outcome="prepared",
                root_cause="Audit view lacked drawn sub-tabs.",
                discussions="",
                fix_applied="Implemented sub-tabs, filter popover, and AdminPagination.",
                verification="19 editor unit tests passed.",
            ),
            checks=(
                {
                    "kind": "web-unit",
                    "path": "apps/web/src/canonical-app-path.test.tsx",
                    "executed_cases": 14,
                    "exit": 0,
                },
            ),
            evidence_pack=pack,
            uploaded_files=uploaded,
            secrets=lease.secrets,
        )

        assert desc.startswith("Closes #2389\n\n## Summary\n")
        assert "## Evidence (level 4–5, compose stack)" in desc
        assert (
            "**Build identity**: branch `fix/issue-2389` @ `f8b9dca82000`; compose stack `http://127.0.0.1:3000` (S8 seed, seeded fixtures only)."
            in desc
        )
        assert (
            "| Drawn sub-tabs \\| desktop | PASS | 5 | ![ar-audit-desktop-light](/uploads/hash-1/ar-audit-desktop-light.png)"
            in desc
        )
        assert "![ar-main-flow](/uploads/hash-2/ar-main-flow.webm)" in desc
        assert "123456789!@#" not in desc
        assert "/home/hrywi" not in desc
    finally:
        lease.close()


def test_compose_evidence_config_validates_project_ids_and_redacts_bootstrap_secrets(tmp_path):
    projects = tmp_path / "projects.toml"
    projects.write_text('[[projects]]\nid=7718\npath="devops/scripts/banter"\n')
    loaded = Settings.load(
        tmp_path,
        {"PROJECTS_FILE": str(projects), "COMPOSE_EVIDENCE_PROJECT_IDS": "7718"},
    )
    assert loaded.compose_evidence_projects == frozenset({7718})
    assert "dev-bootstrap-token" in loaded.secrets

    with pytest.raises(ConfigError):
        Settings.load(
            tmp_path,
            {"PROJECTS_FILE": str(projects), "COMPOSE_EVIDENCE_PROJECT_IDS": "9999"},
        )


def test_packaged_runner_loads_wheel_prompts_over_stale_root_checkout(
    settings, tmp_path, monkeypatch
):
    stale_root = tmp_path / "stale-checkout"
    (stale_root / "prompts").mkdir(parents=True)
    (stale_root / "prompts" / "issue_fix.md").write_text("STALE_OLD_PROMPT")

    packaged_root = tmp_path / "wheel-package"
    (packaged_root / "prompts").mkdir(parents=True)
    (packaged_root / "prompts" / "issue_fix.md").write_text("PACKAGED_WHEEL_PROMPT")

    monkeypatch.setattr(
        "autofix.runner.release_identity",
        lambda: {"version": "1.0.0rc19", "kind": "primary", "source": "packaged"},
    )
    monkeypatch.setattr("autofix.runner.files", lambda _pkg: packaged_root)

    cfg = replace(settings, root=stale_root)
    assert Runner(cfg)._prompt_source("issue_fix.md") == "PACKAGED_WHEEL_PROMPT"


def test_evidence_runner_run_quiet_logs_to_file_and_tails_redacted_errors(tmp_path, capsys):
    import subprocess
    import sys

    from autofix.evidence_runner import ADMIN_PASSWORD, _run_quiet

    ok_log = tmp_path / "ok.log"
    _run_quiet(
        [sys.executable, "-c", "print('noisy layer ' * 200)"],
        cwd=tmp_path,
        log_path=ok_log,
        label="quiet build",
        timeout=10,
    )
    out = capsys.readouterr().out
    assert "[evidence] quiet build ok (log: ok.log)" in out
    assert "noisy layer" not in out
    assert "noisy layer" in ok_log.read_text()

    fail_log = tmp_path / "fail.log"
    with pytest.raises(subprocess.CalledProcessError):
        _run_quiet(
            [
                sys.executable,
                "-c",
                f"import sys; print('line1'); print('secret={ADMIN_PASSWORD}'); sys.exit(1)",
            ],
            cwd=tmp_path,
            log_path=fail_log,
            label="failing build",
            timeout=10,
            tail_lines=10,
        )
    err_out = capsys.readouterr().out
    assert "[evidence] failing build failed (exit 1)" in err_out
    assert "<REDACTED>" in err_out
    assert ADMIN_PASSWORD not in err_out


def test_evidence_lease_installs_and_cleans_reusable_js_helpers(git_repo, tmp_path):
    import shutil
    import subprocess

    repo_path, _ = git_repo
    lease = EvidenceLease(marker=MARKER_A, temp_root=tmp_path)
    instructions = lease.prepare(repo_path)
    try:
        assert lease.js_helper_path is not None and lease.js_helper_path.is_file()
        assert lease.js_helper_path.name == f"{MARKER_A}-evidence-helpers.mjs"
        for fn in ("signInWithOtp", "apiJson", "convertWebmToMp4", "writeManifest"):
            assert fn in instructions

        node = shutil.which("node")
        if node:
            (lease.artifacts_dir / "shot.png").write_bytes(VALID_PNG)
            script = (
                f"import * as h from {json.dumps(str(lease.js_helper_path.resolve()))};"
                "if (typeof h.signInWithOtp !== 'function' || typeof h.apiJson !== 'function' || "
                "typeof h.convertWebmToMp4 !== 'function' || typeof h.writeManifest !== 'function') "
                "throw new Error('missing export');"
                f"h.writeManifest({json.dumps(str(lease.artifacts_dir))}, 's8', "
                "[{ claim: 'UI renders', files: ['shot.png'], record: 'ok' }]);"
            )
            res = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
            assert res.returncode == 0, res.stderr
            pack = lease.collect()
            assert pack is not None
            assert pack.seed == "s8"
            assert pack.claims[0].claim == "UI renders"
            assert "shot.png" in pack.files
    finally:
        helper_path = lease.js_helper_path
        lease.close()
        assert helper_path is not None and not helper_path.exists()
