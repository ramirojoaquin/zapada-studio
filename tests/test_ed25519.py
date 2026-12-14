"""Ed25519 in plain Python against the test vectors of RFC 8032 (section 7.1)."""
from __future__ import annotations

import pytest

from zapada.runtime import ed25519

VECTORS = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24"
     "655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb"
     "00d291612bb0c00"),
]


@pytest.mark.parametrize("seed, public, message, signature", VECTORS)
def test_the_rfc_vectors_are_reproduced_and_verified(seed, public, message, signature):
    assert ed25519.public_key(bytes.fromhex(seed)).hex() == public
    assert ed25519.sign(bytes.fromhex(seed), bytes.fromhex(message)).hex() == signature
    assert ed25519.verify(bytes.fromhex(public), bytes.fromhex(message), bytes.fromhex(signature))


def test_a_changed_message_key_or_signature_is_rejected():
    seed = bytes(range(32))
    public = ed25519.public_key(seed)
    signature = ed25519.sign(seed, b"latest")
    assert ed25519.verify(public, b"latest", signature)
    assert not ed25519.verify(public, b"latest!", signature)
    assert not ed25519.verify(ed25519.public_key(bytes(32)), b"latest", signature)
    assert not ed25519.verify(public, b"latest", signature[:-1] + bytes([signature[-1] ^ 1]))


def test_malformed_input_is_false_and_never_raises():
    seed = bytes(range(32))
    public = ed25519.public_key(seed)
    signature = ed25519.sign(seed, b"x")
    assert not ed25519.verify(public[:31], b"x", signature)
    assert not ed25519.verify(public, b"x", signature[:63])
    assert not ed25519.verify(b"\xff" * 32, b"x", signature)
    assert not ed25519.verify(public, b"x", signature[:32] + (ed25519.ORDER).to_bytes(32, "little"))
