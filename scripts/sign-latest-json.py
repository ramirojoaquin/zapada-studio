"""Signs latest.json for the release: writes <latest.json>.sig with the base64 Ed25519 signature of its exact bytes.

    ZAPADA_UPDATE_SIGNING_KEY=<base64 seed> python scripts/sign-latest-json.py <latest.json>

The key comes only from the environment (the repository secret in the release workflow); the signature is checked
against `project.UPDATE_PUBLIC_KEY` before it is written, so a wrong secret or a stale embedded key fails the release
instead of shipping an update no app would accept.
"""
from __future__ import annotations

import base64
import binascii
import os
import sys
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_DIR / "src"))

from zapada.runtime import ed25519, updates

KEY_VARIABLE = "ZAPADA_UPDATE_SIGNING_KEY"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    latest = Path(sys.argv[1])
    try:
        seed = base64.b64decode(os.environ.get(KEY_VARIABLE, "").strip(), validate=True)
    except (binascii.Error, ValueError):
        seed = b""
    if len(seed) != ed25519.KEY_BYTES:
        print(f"{KEY_VARIABLE} is missing or is not the base64 of a 32 byte key.", file=sys.stderr)
        return 1
    content = latest.read_bytes()
    signature = base64.b64encode(ed25519.sign(seed, content)).decode("ascii")
    if not updates.is_signature_valid(content, signature):
        print(f"The signature does not check against UPDATE_PUBLIC_KEY of src/zapada/project.py: the key in "
              f"{KEY_VARIABLE} is not the one embedded in the app.", file=sys.stderr)
        return 1
    signature_file = latest.with_name(latest.name + ".sig")
    signature_file.write_text(signature + "\n", encoding="ascii")
    print(f"Wrote {signature_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
