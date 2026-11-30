"""Build and write one approved local coordinated release manifest."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT.parent / "gitlab-autofix-frontend"
VERSION = "1.0.0-rc.18"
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
    parser.add_argument("--private-origin")
    parser.add_argument("--frontend", type=Path, default=FRONTEND)
    arguments = parser.parse_args()
    frontend_repo = arguments.frontend.resolve()
    os.umask(0o077)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "src"))
    from autofix.release_artifacts import ArtifactError, inspect_pair
    from autofix.release_manifest import ManifestError, ReleaseManifest

    try:
        manifest = ReleaseManifest.create(
            release_id=VERSION,
            repositories={"backend": ROOT, "frontend": frontend_repo},
            tags={"backend": TAG, "frontend": TAG},
            toolchain={
                "python": arguments.python,
                "uv": arguments.uv,
                "node": arguments.node,
                "pnpm": arguments.pnpm,
                "hatchling": importlib.metadata.version("hatchling"),
                "waitress": importlib.metadata.version("waitress"),
                "vite": json.loads(
                    (frontend_repo / "node_modules/vite/package.json").read_text()
                )["version"],
                "typescript": json.loads(
                    (frontend_repo / "node_modules/typescript/package.json").read_text()
                )["version"],
            },
            primary=arguments.primary,
            fallback=arguments.fallback,
            policy={},
            private_origin=arguments.private_origin,
        )
        pair = inspect_pair(
            arguments.primary / "backend",
            arguments.primary / "frontend",
            arguments.fallback / "backend",
            arguments.fallback / "frontend",
            release_id=VERSION,
            private_origin=arguments.private_origin,
        )
        manifest.data["resources"] = {
            "contract_sha256": pair["backend"]["primary"]["contract_sha256"],
            "policy_sha256": pair["backend"]["primary"]["policy_sha256"],
            "prompt_sha256": pair["backend"]["primary"]["prompt_sha256"],
            "schema": pair["backend"]["primary"]["schema"],
            "frontend": pair["frontend"],
        }
        manifest.data["dependency_locks"] = {
            "backend_uv_sha256": hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest(),
            "frontend_pnpm_sha256": hashlib.sha256(
                (frontend_repo / "pnpm-lock.yaml").read_bytes()
            ).hexdigest(),
        }
        manifest.write(arguments.output)
    except (ManifestError, ArtifactError) as error:
        print(json.dumps({"status": "blocked", "reason_code": error.code}))
        return 1
    print(json.dumps({"status": "written", "manifest": str(arguments.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
