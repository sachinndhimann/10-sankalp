"""Web Push (RFC 8030) with VAPID (RFC 8292) and aes128gcm payload encryption (RFC 8291), using only `cryptography`.

Written out here rather than with the pywebpush package, whose http-ece dependency no longer builds on current Python tooling.
"""
import base64
import json
import os
import time
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import settings


def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _private():
    return ec.derive_private_key(int.from_bytes(b64d(settings.vapid_private_key), "big"), ec.SECP256R1())


def configured() -> bool:
    return bool(settings.vapid_private_key and settings.vapid_subject)


def public_key() -> str:
    """The VAPID public key in the form browsers want (uncompressed point, base64url)."""
    return b64e(_private().public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def generate_private_key() -> str:
    return b64e(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def _vapid_header(endpoint: str) -> str:
    u = urlparse(endpoint)
    head = b64e(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64e(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": settings.vapid_subject}, separators=(",", ":")).encode())
    signing = f"{head}.{claims}".encode()
    r, s = decode_dss_signature(_private().sign(signing, ec.ECDSA(hashes.SHA256())))
    return f"vapid t={head}.{claims}.{b64e(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public_key()}"


def encrypt(payload: bytes, p256dh: str, auth: str) -> bytes:
    """aes128gcm content coding for one message (a single record)."""
    ua_pub = b64d(p256dh)
    as_key = ec.generate_private_key(ec.SECP256R1())
    as_pub = as_key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = as_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = HKDF(hashes.SHA256(), 32, b64d(auth), b"WebPush: info\x00" + ua_pub + as_pub).derive(shared)
    salt = os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_pub)]) + as_pub + body


def send(endpoint: str, p256dh: str, auth: str, payload: dict, ttl: int = 3600) -> str:
    """Send one push. Returns 'ok', 'gone' (the subscription is dead and should be deleted) or 'error'."""
    try:
        r = requests.post(endpoint, data=encrypt(json.dumps(payload).encode(), p256dh, auth), timeout=15, headers={
            "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl), "Urgency": "normal",
            "Authorization": _vapid_header(endpoint)})
    except (requests.RequestException, ValueError):
        return "error"
    if r.status_code in (200, 201, 202):
        return "ok"
    return "gone" if r.status_code in (404, 410) else "error"
