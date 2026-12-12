"""Tor v3 onion service keys: check an hs_ed25519_secret_key file and work out its address.

The file is Tor's: a 32-byte header "== ed25519v1-secret: type0 ==" padded with zeros, then the
64-byte expanded ed25519 secret key (the clamped scalar a, then the hash prefix). The address is
base32(pubkey | checksum | version) + ".onion", with pubkey = a·B (rend-spec-v3 §6).
"""

import base64
import hashlib

HEADER = b"== ed25519v1-secret: type0 ==\x00\x00\x00"
assert len(HEADER) == 32

_P = 2**255 - 19
_D = -121665 * pow(121666, _P - 2, _P) % _P
_BY = 4 * pow(5, _P - 2, _P) % _P


def _xrecover(y):
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * pow(2, (_P - 1) // 4, _P) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_B = (_xrecover(_BY), _BY, 1, _xrecover(_BY) * _BY % _P)


def _add(p, q):
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = (y1 - x1) * (y2 - x2) % _P
    b = (y1 + x1) * (y2 + x2) % _P
    c = t1 * 2 * _D * t2 % _P
    d = z1 * 2 * z2 % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _encode(p):
    x, y, z, _ = p
    zi = pow(z, _P - 2, _P)
    x, y = x * zi % _P, y * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def onion_address(pubkey):
    version = b"\x03"
    checksum = hashlib.sha3_256(b".onion checksum" + pubkey + version).digest()[:2]
    return base64.b32encode(pubkey + checksum + version).decode().lower() + ".onion"


def check(data):
    """The .onion address of a Tor v3 secret key file, or ValueError saying what is wrong."""
    if len(data) != 96:
        raise ValueError(f"not a Tor onion key file: {len(data)} bytes, expected 96 (hs_ed25519_secret_key)")
    if data[:32] != HEADER:
        raise ValueError("not a Tor v3 onion secret key (its header is not '== ed25519v1-secret: type0 ==')")
    a = data[32:64]
    if a[0] & 7 or a[31] & 128 or not a[31] & 64:
        raise ValueError("the key inside the file is not a valid ed25519 secret key")
    scalar = int.from_bytes(a, "little")
    return onion_address(_encode(_mul(scalar, _B)))
