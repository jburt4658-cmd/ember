#!/usr/bin/env python3
"""Developer Console submissions: decrypting them, and store sources.

    submission.py decrypt DIR KEY.pem OUT.zip
        DIR holds submission.json and parts/part-NNN.bin (as uploaded by the
        console). Joins the parts, unwraps the game key with the RSA private
        key (RSA-OAEP, SHA-256) and decrypts to OUT.zip.

    submission.py join DIR OUT.enc
        Joins the parts (still encrypted), for storing in the store-sources release.

    submission.py open-source DESCRIPTOR.json ENC KEY.pem OUT.zip
        Decrypts a published store source (used when the store is built).

The encrypted format is emberlicence's chunked AES-256-GCM (the console writes
the same format with WebCrypto).
"""
import base64
import glob
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "overlay", "opt", "ember", "lib"))
import emberlicence as el  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding  # noqa: E402


def unwrap(key_pem_path, wrapped_b64):
    key = serialization.load_pem_private_key(open(key_pem_path, "rb").read(), password=None)
    return key.decrypt(base64.b64decode(wrapped_b64),
                       padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None))


def join(d, out):
    parts = sorted(glob.glob(os.path.join(d, "parts", "part-*.bin")))
    meta = json.load(open(os.path.join(d, "submission.json")))
    if len(parts) != int(meta.get("parts", -1)):
        raise SystemExit(f"expected {meta.get('parts')} parts, found {len(parts)}")
    with open(out, "wb") as fo:
        for p in parts:
            with open(p, "rb") as fi:
                while True:
                    b = fi.read(1 << 20)
                    if not b:
                        break
                    fo.write(b)
    return meta


def main():
    a = sys.argv[1:]
    if a[:1] == ["decrypt"] and len(a) == 4:
        d, key, out = a[1:]
        enc = out + ".enc"
        meta = join(d, enc)
        game_key = unwrap(key, meta["wrapped_key"])
        el.decrypt_file(game_key, enc, out)
        os.remove(enc)
        print(f"decrypted {meta.get('id')} {meta.get('version')}: {os.path.getsize(out)} bytes")
    elif a[:1] == ["join"] and len(a) == 3:
        join(a[1], a[2])
    elif a[:1] == ["open-source"] and len(a) == 5:
        desc, enc, key, out = a[1:]
        meta = json.load(open(desc))
        el.decrypt_file(unwrap(key, meta["wrapped_key"]), enc, out)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
