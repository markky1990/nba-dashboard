"""Phone alerts (Web Push) without extra services: VAPID signing (RFC 8292) and aes128gcm payload encryption (RFC 8291), using only `cryptography`.

The server's signing key is made on first use and kept on the data volume (never in the code, never sent anywhere); phones get only its public half."""
import base64, hashlib, hmac, json, os, struct, time
from urllib.parse import urlparse
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SUBJECT = "https://nba-dashboard.fly.dev"        # who is sending (the push services ask for a contact; the site address, no personal details)

def b64u(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def b64d(s): s = s.encode() if isinstance(s, str) else s; return base64.urlsafe_b64decode(s + b"=" * (-len(s) % 4))

def _raw_pub(key): return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

def load_key(path):
    """The site's signing key: read it, or make it once (file readable by the server only)."""
    if os.path.exists(path):
        with open(path, "rb") as f: return serialization.load_pem_private_key(f.read(), None)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f: f.write(pem)
    os.replace(path + ".tmp", path); return key

def public_key(key): return b64u(_raw_pub(key))

def vapid_header(key, endpoint, now=None):
    u = urlparse(endpoint); aud = f"{u.scheme}://{u.netloc}"
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64u(json.dumps({"aud": aud, "exp": int((now or time.time()) + 12 * 3600), "sub": SUBJECT}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    jwt = f"{head}.{body}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return f"vapid t={jwt}, k={public_key(key)}"

def _hkdf(salt, ikm, info, n):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]

def encrypt(payload, p256dh, auth, _server_key=None, _salt=None):
    """aes128gcm body for one phone (its public key p256dh and auth secret, as the browser gave them)."""
    ua_pub = b64d(p256dh); secret = b64d(auth)
    sk = _server_key or ec.generate_private_key(ec.SECP256R1()); as_pub = _raw_pub(sk)
    shared = sk.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = _hkdf(secret, shared, b"WebPush: info\x00" + ua_pub + as_pub, 32)
    salt = _salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16); nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(as_pub)) + as_pub + ct

def send(key, sub, message, ttl=3600):
    """Send one alert. Returns the push service's status code (201 = delivered to it; 404/410 = this phone unsubscribed)."""
    body = encrypt(json.dumps(message).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    r = requests.post(sub["endpoint"], data=body, timeout=15, headers={"Authorization": vapid_header(key, sub["endpoint"]), "TTL": str(ttl),
                      "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "Urgency": "high"})
    return r.status_code
