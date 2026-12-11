"""Worker-owned Compose Level-5 evidence lease, validation, and guaranteed teardown."""

import json
import os
import re
import shutil
import stat
import struct
import subprocess
import zlib
from collections import Counter
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
WEBM_MAGIC = b"\x1a\x45\xdf\xa3"
SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.(?:png|webm|mp4)$")
MARKER_RE = re.compile(r"^autofix-[a-f0-9]{32}$")
BOOTSTRAP_SECRETS = ("dev-bootstrap-token", "".join(("123456789", "!@#")))
MIN_PNG_WIDTH = 320
MIN_PNG_HEIGHT = 200
MAX_PNG_RAW_BYTES = 32 * 1024 * 1024
MAX_UNIFORM_PIXEL_RATIO = 0.985


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _validate_png_screenshot(data: bytes, fname: str) -> None:
    """Validate PNG structure, minimum viewport dimensions, and non-blank rendered pixels."""
    if not data.startswith(PNG_MAGIC):
        raise EvidencePackError(f"File {fname} is not a valid PNG")
    offset = 8
    width = height = bit_depth = color_type = interlace = None
    idat_parts: list[bytes] = []
    while offset + 8 <= len(data):
        length, chunk_type = struct.unpack(">I4s", data[offset : offset + 8])
        offset += 8
        if offset + length + 4 > len(data):
            raise EvidencePackError(f"File {fname} has a truncated PNG chunk")
        chunk_data = data[offset : offset + length]
        offset += length + 4  # skip CRC
        if chunk_type == b"IHDR":
            if length != 13:
                raise EvidencePackError(f"File {fname} has an invalid PNG IHDR")
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", chunk_data
            )
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            break
    if width is None or height is None or not idat_parts:
        raise EvidencePackError(f"File {fname} is not a valid PNG")
    if width < MIN_PNG_WIDTH or height < MIN_PNG_HEIGHT:
        raise EvidencePackError(
            f"Screenshot {fname} is too small ({width}x{height}; "
            f"minimum {MIN_PNG_WIDTH}x{MIN_PNG_HEIGHT})"
        )
    # Pixel-uniformity check for standard non-interlaced 8-bit RGB/RGBA screenshots
    # (what Playwright/Chromium emits). Rejects blank grey/white screens and lone loading dots.
    if interlace != 0 or bit_depth != 8 or color_type not in (2, 6):
        return
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    expected_raw = height * (1 + stride)
    if expected_raw > MAX_PNG_RAW_BYTES:
        return
    try:
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(b"".join(idat_parts), MAX_PNG_RAW_BYTES + 1)
    except zlib.error as exc:
        raise EvidencePackError(f"File {fname} has corrupt PNG image data") from exc
    if len(raw) < expected_raw:
        raise EvidencePackError(f"File {fname} has truncated PNG image data")

    row_step = max(1, height // 90)
    col_step = max(1, width // 160)
    counts: Counter[tuple[int, int, int]] = Counter()
    sampled = 0
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        filt = raw[pos]
        pos += 1
        src = raw[pos : pos + stride]
        pos += stride
        if filt == 0:
            cur = bytearray(src)
        elif filt == 1:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + left) & 0xFF
        elif filt == 2:
            cur = bytearray((src[i] + prev[i]) & 0xFF for i in range(stride))
        elif filt == 3:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise EvidencePackError(f"File {fname} uses unsupported PNG filter {filt}")
        if y % row_step == 0:
            for x in range(0, width, col_step):
                base = x * bpp
                counts[(cur[base] >> 3, cur[base + 1] >> 3, cur[base + 2] >> 3)] += 1
                sampled += 1
        prev = cur

    if sampled > 0:
        dominant = counts.most_common(1)[0][1]
        ratio = dominant / sampled
        if ratio >= MAX_UNIFORM_PIXEL_RATIO:
            raise EvidencePackError(
                f"Screenshot {fname} appears blank or unrendered "
                f"({ratio * 100:.1f}% uniform background); wait for UI hydration before capturing"
            )


class EvidencePackError(RuntimeError):
    pass


@dataclass(frozen=True)
class EvidenceClaim:
    claim: str
    result: str
    level: str
    record: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class ValidatedEvidencePack:
    seed: str
    claims: tuple[EvidenceClaim, ...]
    files: dict[str, Path]


class EvidenceLease:
    def __init__(
        self,
        *,
        marker: str,
        minio_image: str = "elestio/minio:latest",
        mailpit_image: str = "axllent/mailpit:v1.21.8",
        temp_root: Path | None = None,
    ):
        if not MARKER_RE.fullmatch(marker):
            raise EvidencePackError("Invalid evidence ownership marker")
        self.marker = marker
        self.minio_image = minio_image
        self.mailpit_image = mailpit_image
        base_tmp = Path(temp_root or "/tmp/opencode")
        base_tmp.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.root = base_tmp / f"autofix-evidence-{marker}"
        self.artifacts_dir = self.root / "artifacts"
        self.lock_path = base_tmp / "autofix-evidence-stack.lock"
        self.status_path = base_tmp / "autofix-evidence-stack-status.json"
        self.compose_project = f"autofix-ev-{marker[-12:]}"
        self.helper_path: Path | None = None
        self.js_helper_path: Path | None = None
        self.runner_module_path: Path | None = None
        self.workspace: Path | None = None
        self.closed = False

    @property
    def secrets(self) -> tuple[str, ...]:
        return BOOTSTRAP_SECRETS

    def prepare(self, workspace: Path) -> str:
        git_dir = workspace / ".git"
        if not git_dir.is_dir() or git_dir.is_symlink():
            raise EvidencePackError("Evidence helper requires an app-owned Git clone")
        if self.root.exists() or self.root.is_symlink():
            raise EvidencePackError("Refusing to reuse an existing evidence directory")
        self.root.mkdir(parents=True, mode=0o700)
        self.artifacts_dir.mkdir(parents=True, mode=0o700)
        self.workspace = workspace

        runner_body = files("autofix").joinpath("evidence_runner.py").read_text()
        runner_file = self.root / "runner.py"
        fd_r = os.open(runner_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o500)
        with os.fdopen(fd_r, "w") as handle:
            handle.write(runner_body)
        self.runner_module_path = runner_file

        js_helper_body = files("autofix").joinpath("evidence_helpers.mjs").read_text()
        js_helper_path = git_dir / f"{self.marker}-evidence-helpers.mjs"
        if js_helper_path.exists() or js_helper_path.is_symlink():
            raise EvidencePackError("Refusing to overwrite an existing evidence JS helper")
        fd_j = os.open(js_helper_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o500)
        with os.fdopen(fd_j, "w") as handle:
            handle.write(js_helper_body)
        self.js_helper_path = js_helper_path

        cfg_file = self.root / "config.json"
        cfg_data = {
            "marker": self.marker,
            "workspace": str(workspace.resolve()),
            "evidence_root": str(self.root.resolve()),
            "lock_path": str(self.lock_path),
            "status_path": str(self.status_path),
            "minio_image": self.minio_image,
            "mailpit_image": self.mailpit_image,
            "compose_project": self.compose_project,
            "js_helper_path": str(js_helper_path.resolve()),
        }
        fd_c = os.open(cfg_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd_c, "w") as handle:
            json.dump(cfg_data, handle, indent=2)
            handle.write("\n")

        shim_path = git_dir / f"{self.marker}-evidence.py"
        if shim_path.exists() or shim_path.is_symlink():
            raise EvidencePackError("Refusing to overwrite an existing evidence helper")
        shim_code = (
            "#!/usr/bin/env python3\n"
            "import runpy, sys\n"
            f"sys.argv[1:1] = ['--config', {str(cfg_file)!r}]\n"
            f"runpy.run_path({str(runner_file)!r}, run_name='__main__')\n"
        )
        fd_s = os.open(shim_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o500)
        with os.fdopen(fd_s, "w") as handle:
            handle.write(shim_code)
        self.helper_path = shim_path

        return (
            "Compose Level-5 UI/runtime evidence capability is available WHEN NEEDED.\n"
            "- Run it ONLY when the issue or review findings involve UI, web/PWA "
            "layout/interactions, or Level-5 compose/runtime acceptance. Skip it on pure "
            "backend/unit/PG-only tasks.\n"
            "- Never modify docker-compose.yml or docker-compose.prod.yml, and never run raw "
            "`docker compose` directly. Put temporary capture scripts in /tmp/opencode/ "
            "(outside the repo) so git status remains clean.\n"
            f"- Invoke: python3 .git/{shim_path.name} "
            "[--seed reset-and-seed|s8|s0] -- node /tmp/opencode/capture.mjs\n"
            "  The wrapper serializes via a host lock (waiting if occupied), boots an isolated "
            "Banter Compose stack on a free loopback port, bootstraps Initial Admin "
            "(or runs --seed), and tears down (`down -v --rmi local`) automatically.\n"
            f"- Pre-tested ESM helper available at .git/{js_helper_path.name} "
            "(also in process.env.AUTOFIX_EVIDENCE_HELPERS) exporting:\n"
            "  * signInWithOtp(page, { baseUrl, mailpitUrl, email, password }) -> { bearer }\n"
            "  * apiJson(page, bearer, method, path, opts)\n"
            "  * convertWebmToMp4(webmPath, mp4Path, { startSec, maxDurationSec })\n"
            "  * writeManifest(evidenceDir, seed, claims)\n"
            "  Prefer importing these helpers instead of rewriting OTP/Mailpit/ffmpeg/manifest "
            "boilerplate from scratch.\n"
            "- Inside your Playwright/Node script (`@playwright/test` from apps/web), read:\n"
            "  * AUTOFIX_EVIDENCE_BASE_URL (SPA + /api/v1 + /ws)\n"
            "  * AUTOFIX_EVIDENCE_MAILPIT_URL (read OTP via GET /api/v1/messages after login)\n"
            "  * AUTOFIX_EVIDENCE_DATABASE_URL (compose Postgres if extra setup is needed)\n"
            "  * AUTOFIX_EVIDENCE_ADMIN_EMAIL / AUTOFIX_EVIDENCE_ADMIN_PASSWORD\n"
            "  * AUTOFIX_EVIDENCE_DIR (save .png/.webm/.mp4 files AND manifest.json here)\n"
            "  * `ffmpeg` is pre-installed on PATH (`libx264`/`libvpx`) if `<30s` .mp4 conversion "
            "from Playwright `recordVideo` is needed; do not pip-install ffmpeg tools.\n"
            "- Write `${process.env.AUTOFIX_EVIDENCE_DIR}/manifest.json`: "
            '{"seed": "admin-setup", "claims": [{"claim": "...", "result": "PASS", '
            '"level": "5", "record": "concise non-secret proof note", '
            '"files": ["example.png"]}]}.\n'
            "  The worker validates manifest.json (rejecting blank/unrendered PNGs — wait for\n"
            "  UI hydration before taking screenshots), uploads screenshots/videos to GitLab, and "
            "embeds `## Evidence (level 4-5, compose stack)` into the MR description.\n"
        )

    def collect(self) -> ValidatedEvidencePack | None:
        manifest_path = self.artifacts_dir / "manifest.json"
        if not manifest_path.exists():
            return None
        info = manifest_path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_size > 256 * 1024
        ):
            raise EvidencePackError("Unsafe or oversized evidence manifest.json")
        try:
            raw = json.loads(manifest_path.read_text())
        except (OSError, ValueError) as exc:
            raise EvidencePackError("Invalid JSON in evidence manifest.json") from exc
        if not isinstance(raw, dict):
            raise EvidencePackError("Evidence manifest.json must be an object")
        raw_claims = raw.get("claims")
        if not isinstance(raw_claims, list) or not 1 <= len(raw_claims) <= 32:
            raise EvidencePackError("Evidence manifest.json must contain 1..32 claims")
        seed = str(raw.get("seed") or "compose-fixtures").strip()[:120]
        claims = []
        validated_files: dict[str, Path] = {}
        for entry in raw_claims:
            if not isinstance(entry, dict):
                raise EvidencePackError("Each evidence claim must be an object")
            claim_text = str(entry.get("claim") or "").strip()
            if not claim_text:
                raise EvidencePackError("Evidence claim text cannot be empty")
            result_text = str(entry.get("result") or "PASS").strip()[:32]
            level_text = str(entry.get("level") or "5").strip()[:16]
            record_text = str(entry.get("record") or "").strip()
            fnames = entry.get("files") or []
            if not isinstance(fnames, list) or len(fnames) > 8:
                raise EvidencePackError("Evidence claim files must be a bounded list")
            clean_names = []
            for fname in fnames:
                if not isinstance(fname, str) or not SAFE_FILE.fullmatch(fname):
                    raise EvidencePackError(f"Unsupported evidence file name: {fname!r}")
                fpath = self.artifacts_dir / fname
                finfo = fpath.lstat() if fpath.exists() or fpath.is_symlink() else None
                if (
                    finfo is None
                    or not stat.S_ISREG(finfo.st_mode)
                    or finfo.st_uid != os.getuid()
                    or not 1 <= finfo.st_size <= 10 * 1024 * 1024
                ):
                    raise EvidencePackError(f"Missing or invalid evidence file: {fname}")
                if fname.endswith(".png"):
                    _validate_png_screenshot(fpath.read_bytes(), fname)
                else:
                    head = fpath.read_bytes()[:12]
                    if fname.endswith(".webm") and not head.startswith(WEBM_MAGIC):
                        raise EvidencePackError(f"File {fname} is not a valid WebM")
                    if fname.endswith(".mp4") and head[4:8] != b"ftyp":
                        raise EvidencePackError(f"File {fname} is not a valid MP4")
                validated_files[fname] = fpath
                clean_names.append(fname)
            claims.append(
                EvidenceClaim(
                    claim=claim_text,
                    result=result_text,
                    level=level_text,
                    record=record_text,
                    files=tuple(clean_names),
                )
            )
        if len(validated_files) > 16:
            raise EvidencePackError("Evidence pack exceeds 16 uploaded media files")
        return ValidatedEvidencePack(
            seed=seed,
            claims=tuple(claims),
            files=validated_files,
        )

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            override = self.root / "override.yml"
            if self.workspace and override.is_file():
                subprocess.run(
                    [
                        "docker",
                        "compose",
                        "-p",
                        self.compose_project,
                        "-f",
                        str(self.workspace / "docker-compose.yml"),
                        "-f",
                        str(override),
                        "down",
                        "-v",
                        "--rmi",
                        "local",
                    ],
                    cwd=self.workspace,
                    capture_output=True,
                    timeout=180,
                    check=False,
                )
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            if self.helper_path:
                self.helper_path.unlink(missing_ok=True)
            if self.js_helper_path:
                self.js_helper_path.unlink(missing_ok=True)
            shutil.rmtree(self.root, ignore_errors=True)
