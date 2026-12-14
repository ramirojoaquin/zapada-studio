"""Ed25519 signatures (RFC 8032) in plain Python, standard library only.

The installed app verifies with it the signature of `latest.json` (see `zapada.runtime.updates`), so no cryptography
package has to travel in the installers for one check a day. Verification handles only public data, so the lack of
constant-time arithmetic does not matter there; `sign` and `public_key` exist for the release scripts and the tests,
which run on a maintainer's machine and in CI, never inside the app. It follows the reference code of the RFC (section
6) and is checked against its test vectors in tests/test_ed25519.py.
"""
from __future__ import annotations

import hashlib

FIELD = 2**255 - 19
ORDER = 2**252 + 27742317777372353535851937790883648493
CURVE_D = -121665 * pow(121666, FIELD - 2, FIELD) % FIELD
SQRT_MINUS_ONE = pow(2, (FIELD - 1) // 4, FIELD)
KEY_BYTES = 32
SIGNATURE_BYTES = 64

Point = tuple[int, int, int, int]


def _hash_to_scalar(data: bytes) -> int:
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % ORDER


def _add(first: Point, second: Point) -> Point:
    a = (first[1] - first[0]) * (second[1] - second[0]) % FIELD
    b = (first[1] + first[0]) * (second[1] + second[0]) % FIELD
    c = 2 * first[3] * second[3] * CURVE_D % FIELD
    d = 2 * first[2] * second[2] % FIELD
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % FIELD, g * h % FIELD, f * g % FIELD, e * h % FIELD


def _multiply(scalar: int, point: Point) -> Point:
    result: Point = (0, 1, 1, 0)
    while scalar > 0:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _is_equal(first: Point, second: Point) -> bool:
    return ((first[0] * second[2] - second[0] * first[2]) % FIELD == 0
            and (first[1] * second[2] - second[1] * first[2]) % FIELD == 0)


def _recover_x(y: int, sign: int) -> int | None:
    if y >= FIELD:
        return None
    x_squared = (y * y - 1) * pow(CURVE_D * y * y + 1, FIELD - 2, FIELD) % FIELD
    if x_squared == 0:
        return None if sign else 0
    x = pow(x_squared, (FIELD + 3) // 8, FIELD)
    if (x * x - x_squared) % FIELD != 0:
        x = x * SQRT_MINUS_ONE % FIELD
    if (x * x - x_squared) % FIELD != 0:
        return None
    return FIELD - x if (x & 1) != sign else x


def _base_point() -> Point:
    y = 4 * pow(5, FIELD - 2, FIELD) % FIELD
    x = _recover_x(y, 0)
    assert x is not None
    return x, y, 1, x * y % FIELD


BASE = _base_point()


def _compress(point: Point) -> bytes:
    z_inverse = pow(point[2], FIELD - 2, FIELD)
    x, y = point[0] * z_inverse % FIELD, point[1] * z_inverse % FIELD
    return (y | ((x & 1) << 255)).to_bytes(KEY_BYTES, "little")


def _decompress(encoded: bytes) -> Point | None:
    value = int.from_bytes(encoded, "little")
    y = value & ((1 << 255) - 1)
    x = _recover_x(y, value >> 255)
    return None if x is None else (x, y, 1, x * y % FIELD)


def _expand(seed: bytes) -> tuple[int, bytes]:
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    return (scalar & ((1 << 254) - 8)) | (1 << 254), digest[32:]


def public_key(seed: bytes) -> bytes:
    """The 32 bytes of the public key of a 32 byte secret seed."""
    return _compress(_multiply(_expand(seed)[0], BASE))


def sign(seed: bytes, message: bytes) -> bytes:
    scalar, prefix = _expand(seed)
    public = _compress(_multiply(scalar, BASE))
    nonce = _hash_to_scalar(prefix + message)
    commitment = _compress(_multiply(nonce, BASE))
    challenge = _hash_to_scalar(commitment + public + message)
    return commitment + ((nonce + challenge * scalar) % ORDER).to_bytes(32, "little")


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    """True only if `signature` is the valid signature of `message` by the owner of `public`; malformed input is
    False, never an exception."""
    if len(public) != KEY_BYTES or len(signature) != SIGNATURE_BYTES:
        return False
    key_point = _decompress(public)
    commitment = _decompress(signature[:32])
    proof = int.from_bytes(signature[32:], "little")
    if key_point is None or commitment is None or proof >= ORDER:
        return False
    challenge = _hash_to_scalar(signature[:32] + public + message)
    return _is_equal(_multiply(proof, BASE), _add(commitment, _multiply(challenge, key_point)))
