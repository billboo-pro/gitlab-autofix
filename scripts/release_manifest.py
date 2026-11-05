"""Build and write one approved local G5 coordinated release manifest."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT.parent / "gitlab-autofix-frontend"
VERSION = "1.0.0-rc.1"
TAG = f"v{VERSION}"


def main():
    parser = argparse.ArgumentParser(description="G5 local release manifest")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--fallback", type=Path, required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--uv", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--pnpm", required=True)
    arguments = parser.parse_args()
    os.umask(0o077)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "src"))
    from autofix.release_manifest import ManifestError, ReleaseManifest

    try:
        manifest = ReleaseManifest.create(
            release_id=VERSION,
            repositories={"backend": ROOT, "frontend": FRONTEND},
            tags={"backend": TAG, "frontend": TAG},
            toolchain={
                "python": arguments.python,
                "uv": arguments.uv,
                "node": arguments.node,
                "pnpm": arguments.pnpm,
            },
            primary=arguments.primary,
            fallback=arguments.fallback,
            policy={},
        )
        manifest.write(arguments.output)
    except ManifestError as error:
        print(json.dumps({"status": "blocked", "reason_code": error.code}))
        return 1
    print(json.dumps({"status": "written", "manifest": str(arguments.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
