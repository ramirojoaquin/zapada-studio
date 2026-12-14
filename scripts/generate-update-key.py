"""Generates the Ed25519 key pair that signs latest.json, once, on the maintainer's machine.

    python scripts/generate-update-key.py <private-key-file>

The private key (base64 of a 32 byte seed) is written to <private-key-file> with mode 600; the file must not exist and
must be outside the repository. Its contents are the value of the GitHub repository secret ZAPADA_UPDATE_SIGNING_KEY
(Settings, Secrets and variables, Actions); then delete the file or keep it in a password manager. The public key is
printed: it goes in `UPDATE_PUBLIC_KEY` of src/zapada/project.py, and the next release is the first one apps update
from. Never commit the private key. Losing it only means generating another pair and shipping an app with the new
public key; installed apps then update by hand once.
"""
from __future__ import annotations

import base64
import os
import secrets
import sys
from pathlib import Path

REPOSITORY_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_DIR / "src"))

from zapada.runtime import ed25519


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    destination = Path(sys.argv[1]).expanduser().resolve()
    if destination.is_relative_to(REPOSITORY_DIR):
        print("The private key must not be written inside the repository.", file=sys.stderr)
        return 1
    seed = secrets.token_bytes(ed25519.KEY_BYTES)
    try:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"{destination} already exists; it is not overwritten.", file=sys.stderr)
        return 1
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(base64.b64encode(seed).decode("ascii") + "\n")
    print(f"Private key written to {destination} (value of the secret ZAPADA_UPDATE_SIGNING_KEY).")
    print("Public key for UPDATE_PUBLIC_KEY in src/zapada/project.py:")
    print(base64.b64encode(ed25519.public_key(seed)).decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
