from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\x01"
NONCE_LEN = 12


def _hkdf(master: bytes, info: bytes, length: int = 32) -> bytes:
    # HKDF-SHA256 (RFC 5869), salt = zeros per spec default when not provided.
    prk = hmac.new(b"\x00" * 32, master, hashlib.sha256).digest()
    okm = b""
    t = b""
    counter = 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm += t
        counter += 1
    return okm[:length]


@dataclass(frozen=True)
class DerivedKeys:
    k_enc: bytes
    k_name: bytes
    k_search: bytes
    k_auth: bytes


def derive_keys(password: str, user_salt: bytes, iterations: int = 600_000) -> DerivedKeys:
    master = hashlib.pbkdf2_hmac("sha256", password.encode(), user_salt, iterations, dklen=32)
    return DerivedKeys(
        k_enc=_hkdf(master, b"encstore/enc/v1"),
        k_name=_hkdf(master, b"encstore/name/v1"),
        k_search=_hkdf(master, b"encstore/search/v1"),
        k_auth=_hkdf(master, b"encstore/auth/v1"),
    )


def encrypt_blob(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    return VERSION + nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt_blob(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < 1 + NONCE_LEN + 16 or blob[:1] != VERSION:
        raise ValueError("invalid blob format")
    nonce, ciphertext = blob[1 : 1 + NONCE_LEN], blob[1 + NONCE_LEN :]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise ValueError("integrity_failure: GCM tag verification failed") from exc


def token_for_keyword(k_search: bytes, keyword: str) -> str:
    return hmac.new(k_search, keyword.encode(), hashlib.sha256).hexdigest()
