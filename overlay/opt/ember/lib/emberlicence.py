"""EMBER paid games: licences and encryption (shared by the console and the
store publisher).

How it fits together:

- Each console has its own X25519 key pair, made on first use and kept on its
  system drive (root only). Its public key, and the device id derived from it,
  are listed in store/devices.json when the console is provisioned.
- Licences are small JSON documents signed with the EMBER licence key (Ed25519,
  kept offline by the maker): a "backer" licence gives a console one free paid
  game of its choice.
- When the store is published, every paid game's package is encrypted with its
  own random game key; the game keys are encrypted with a store key; and the
  store key is sealed to every listed console's public key (keyring.json).
  So a package downloaded from the web is useless without a listed console,
  and the console's licence helper only unlocks games the console owns.
"""
import base64
import hashlib
import json
import os
import struct

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"EMBERENC1\n"
CHUNK = 1 << 20


def b64(b):
    return base64.b64encode(b).decode()


def unb64(s):
    return base64.b64decode(s)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def device_id(pub_raw):
    return hashlib.sha256(b"ember-device" + pub_raw).hexdigest()[:16]


# ------------------------------------------------------------- device keys ----
def new_device_key():
    k = x25519.X25519PrivateKey.generate()
    return k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                           serialization.NoEncryption())


def device_pub(priv_raw):
    return x25519.X25519PrivateKey.from_private_bytes(priv_raw).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _kdf(shared, eph_pub, pub):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph_pub + pub,
                info=b"ember-keyring-v1").derive(shared)


def seal(pub_raw, data):
    """Encrypt data so only the holder of pub_raw's private key can read it."""
    eph = x25519.X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = _kdf(eph.exchange(x25519.X25519PublicKey.from_public_bytes(pub_raw)), eph_pub, pub_raw)
    nonce = os.urandom(12)
    return {"e": b64(eph_pub), "n": b64(nonce), "c": b64(AESGCM(key).encrypt(nonce, data, b"ember-seal"))}


def unseal(priv_raw, box):
    priv = x25519.X25519PrivateKey.from_private_bytes(priv_raw)
    pub = device_pub(priv_raw)
    eph_pub = unb64(box["e"])
    key = _kdf(priv.exchange(x25519.X25519PublicKey.from_public_bytes(eph_pub)), eph_pub, pub)
    return AESGCM(key).decrypt(unb64(box["n"]), unb64(box["c"]), b"ember-seal")


# ------------------------------------------------------------ game keys -------
def wrap_key(store_key, game_key, game_id):
    nonce = os.urandom(12)
    return b64(nonce + AESGCM(store_key).encrypt(nonce, game_key, game_id.encode()))


def unwrap_key(store_key, wrapped, game_id):
    raw = unb64(wrapped)
    return AESGCM(store_key).decrypt(raw[:12], raw[12:], game_id.encode())


def encrypt_file(key, src, dst):
    """Chunked AES-256-GCM (works for packages of any size; truncation and
    reordering are detected)."""
    base = os.urandom(8)
    aes = AESGCM(key)
    size = os.path.getsize(src)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(MAGIC + base)
        i, done = 0, 0
        while True:
            chunk = fi.read(CHUNK)
            done += len(chunk)
            last = done >= size
            ct = aes.encrypt(base + struct.pack(">I", i), chunk, b"last" if last else b"more")
            fo.write(struct.pack(">I", len(ct)) + ct)
            i += 1
            if last:
                break


def decrypt_file(key, src, dst):
    """src/dst: paths or binary file objects."""
    aes = AESGCM(key)
    fi = src if hasattr(src, "read") else open(src, "rb")
    fo = dst if hasattr(dst, "write") else open(dst, "wb")
    with fi if fi is not src else _nullctx(), fo if fo is not dst else _nullctx():
        if fi.read(len(MAGIC)) != MAGIC:
            raise ValueError("not an encrypted EMBER package")
        base = fi.read(8)
        i = 0
        while True:
            head = fi.read(4)
            if len(head) < 4:
                raise ValueError("encrypted package is cut short")
            n = struct.unpack(">I", head)[0]
            if n > CHUNK + 64:
                raise ValueError("encrypted package is damaged")
            ct = fi.read(n)
            nonce = base + struct.pack(">I", i)
            try:
                fo.write(aes.decrypt(nonce, ct, b"last"))
                break
            except Exception:
                fo.write(aes.decrypt(nonce, ct, b"more"))   # raises if damaged
            i += 1
        if fi.read(1):
            raise ValueError("encrypted package has extra data")


class _nullctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ------------------------------------------------------------- licences -------
def sign_licence(signing_key_pem, lic):
    key = serialization.load_pem_private_key(signing_key_pem, password=None)
    body = {k: v for k, v in lic.items() if k != "sig"}
    return dict(body, sig=b64(key.sign(canonical(body))))


def verify_licence(public_key_pem, lic):
    key = serialization.load_pem_public_key(public_key_pem)
    if not isinstance(key, ed25519.Ed25519PublicKey):
        return False
    body = {k: v for k, v in lic.items() if k != "sig"}
    try:
        key.verify(unb64(lic.get("sig", "")), canonical(body))
        return True
    except Exception:
        return False
