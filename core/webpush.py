"""Web Push without extra dependencies: RFC 8291 message encryption (aes128gcm) and RFC 8292 VAPID.

The server's VAPID key pair comes from VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY in .env, or, when those are blank,
from DATA_DIR/vapid.json (created on first use, so it survives restarts and lives in the backed-up volume).
Changing the key pair invalidates every phone's subscription: people would have to turn notifications on again.
"""
import base64
import json
import logging
import os
import struct
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

log = logging.getLogger("core.webpush")
RECORD_SIZE = 4096
MAX_PAYLOAD = 3000  # well under one record (4096 − 16 tag − 1 delimiter − header slack)


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _public_bytes(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


@dataclass
class Vapid:
    private_key: ec.EllipticCurvePrivateKey

    @property
    def public_key_b64(self) -> str:
        """What the browser needs as applicationServerKey."""
        return b64u(_public_bytes(self.private_key.public_key()))

    @property
    def private_key_b64(self) -> str:
        return b64u(self.private_key.private_numbers().private_value.to_bytes(32, "big"))

    @classmethod
    def generate(cls):
        return cls(ec.generate_private_key(ec.SECP256R1()))

    @classmethod
    def from_b64(cls, private_b64: str):
        return cls(ec.derive_private_key(int.from_bytes(unb64u(private_b64), "big"), ec.SECP256R1()))

    def jwt(self, endpoint: str, subject: str, ttl: int = 12 * 3600) -> str:
        parts = urlsplit(endpoint)
        header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
        claims = b64u(json.dumps({"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + ttl,
                                  "sub": subject}).encode())
        signing_input = f"{header}.{claims}".encode()
        r, s = decode_dss_signature(self.private_key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
        return f"{header}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


_vapid: Vapid | None = None


def vapid() -> Vapid:
    """The server's key pair: from settings, else DATA_DIR/vapid.json (made on first use)."""
    global _vapid
    if _vapid is not None:
        return _vapid
    if getattr(settings, "VAPID_PRIVATE_KEY", ""):
        _vapid = Vapid.from_b64(settings.VAPID_PRIVATE_KEY)
        return _vapid
    path = settings.DATA_DIR / "vapid.json"
    if path.exists():
        _vapid = Vapid.from_b64(json.loads(path.read_text())["private_key"])
    else:
        _vapid = Vapid.generate()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"public_key": _vapid.public_key_b64, "private_key": _vapid.private_key_b64}))
        os.chmod(path, 0o600)
        log.info("Created VAPID key pair at %s", path)
    return _vapid


def reset_cache():
    global _vapid
    _vapid = None


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291: one aes128gcm record addressed to a browser's subscription keys."""
    ua_public = unb64u(p256dh)
    auth_secret = unb64u(auth)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(server_key.public_key())
    shared = server_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    salt = salt or os.urandom(16)
    ikm = HKDF(hashes.SHA256(), 32, salt=auth_secret, info=b"WebPush: info\x00" + ua_public + as_public).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)  # 0x02 = last (only) record
    return salt + struct.pack("!I", RECORD_SIZE) + bytes([len(as_public)]) + as_public + body


class Gone(Exception):
    """The push service says the subscription no longer exists (404/410): delete it."""


def send(endpoint: str, p256dh: str, auth: str, data: dict, *, ttl: int = 24 * 3600, urgency: str = "normal",
         topic: str = "", timeout: float = 15.0) -> int:
    """Encrypt `data` as JSON and POST it to the push service. Returns the HTTP status; raises Gone."""
    payload = json.dumps(data, ensure_ascii=False).encode()
    if len(payload) > MAX_PAYLOAD:
        data = {**data, "body": (data.get("body") or "")[:400] + "…"}
        payload = json.dumps(data, ensure_ascii=False).encode()[:MAX_PAYLOAD]
    v = vapid()
    subject = getattr(settings, "VAPID_SUBJECT", "") or settings.SITE_URL
    headers = {
        "Authorization": f"vapid t={v.jwt(endpoint, subject)}, k={v.public_key_b64}",
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(ttl),
        "Urgency": urgency,
    }
    if topic:
        headers["Topic"] = topic[:32]
    r = httpx.post(endpoint, content=encrypt(payload, p256dh, auth), headers=headers, timeout=timeout)
    if r.status_code in (404, 410):
        raise Gone(endpoint)
    if r.status_code >= 400:
        raise RuntimeError(f"Push service answered {r.status_code}: {r.text[:200]}")
    return r.status_code
