"""Packaged release kind; a held-fallback build can never enable automation."""

import json
import re
from functools import lru_cache
from pathlib import Path

from . import __version__

KINDS = {"primary", "held-fallback"}
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:rc[0-9]+|-[0-9A-Za-z.-]+)?$")


class ReleaseIdentityError(RuntimeError):
    def __init__(self):
        super().__init__(
            "Packaged release identity is invalid; explicit owner maintenance is required."
        )


@lru_cache(maxsize=1)
def release_identity():
    path = Path(__file__).with_name("release.json")
    if not path.is_file():
        return {"version": __version__, "kind": "primary", "source": "development"}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        raise ReleaseIdentityError() from None
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "kind"}
        or data["kind"] not in KINDS
        or not isinstance(data["version"], str)
        or not VERSION.fullmatch(data["version"])
    ):
        raise ReleaseIdentityError()
    return {**data, "source": "packaged"}
