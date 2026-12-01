from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path

import httpx

from .crypto import DerivedKeys, decrypt_blob, derive_keys, encrypt_blob
from .keywords import TEXT_EXTENSIONS, token_for_query, tokens_for_text


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class EncStoreClient:
    """All cryptography happens here. The coordinator only sees ciphertext and tokens."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.http = httpx.Client(timeout=30)
        self.keys: DerivedKeys | None = None
        self.user_id: str | None = None

    def register(self, user_id: str, password: str, iterations: int = 600_000):
        salt = os.urandom(16)
        keys = derive_keys(password, salt, iterations)
        r = self.http.post(f"{self.base_url}/v1/auth/register", json={
            "user_id": user_id, "kdf_salt_b64": _b64(salt), "kdf_iters": iterations, "auth_key_b64": _b64(keys.k_auth)})
        r.raise_for_status()

    def login(self, user_id: str, password: str):
        r = self.http.get(f"{self.base_url}/v1/auth/params/{user_id}")
        r.raise_for_status()
        p = r.json()
        self.keys = derive_keys(password, base64.b64decode(p["kdf_salt_b64"]), p["kdf_iters"])
        r = self.http.post(f"{self.base_url}/v1/auth/login", json={"user_id": user_id, "auth_key_b64": _b64(self.keys.k_auth)})
        r.raise_for_status()
        self.http.headers["Authorization"] = f"Bearer {r.json()['session_token']}"
        self.user_id = user_id

    def upload_bytes(self, name: str, data: bytes, mode: str = "replication", keyword_text: str | None = None) -> str:
        assert self.keys
        file_id = uuid.uuid4().hex
        aad = file_id.encode()
        blob = encrypt_blob(self.keys.k_enc, data, aad)
        enc_name = encrypt_blob(self.keys.k_name, name.encode(), aad)
        enc_meta = encrypt_blob(self.keys.k_name, json.dumps({"size": len(data)}).encode(), aad)
        text = keyword_text if keyword_text is not None else (data.decode(errors="ignore") if Path(name).suffix.lower() in TEXT_EXTENSIONS else name)
        r = self.http.post(f"{self.base_url}/v1/files", headers={"x-storage-mode": mode}, json={
            "file_id": file_id, "enc_name_b64": _b64(enc_name), "enc_meta_b64": _b64(enc_meta),
            "tokens": tokens_for_text(self.keys.k_search, text), "blob_b64": _b64(blob)})
        r.raise_for_status()
        return file_id

    def upload_file(self, path: str, mode: str = "replication") -> str:
        p = Path(path)
        return self.upload_bytes(p.name, p.read_bytes(), mode=mode)

    def download(self, file_id: str) -> tuple[str, bytes]:
        assert self.keys
        r = self.http.get(f"{self.base_url}/v1/files/{file_id}")
        r.raise_for_status()
        body = r.json()
        aad = file_id.encode()
        name = decrypt_blob(self.keys.k_name, base64.b64decode(body["enc_name_b64"]), aad).decode()
        data = decrypt_blob(self.keys.k_enc, base64.b64decode(body["blob_b64"]), aad)
        return name, data

    def search(self, keyword: str) -> list[str]:
        assert self.keys
        r = self.http.post(f"{self.base_url}/v1/search", json={"token": token_for_query(self.keys.k_search, keyword)})
        r.raise_for_status()
        return [
            decrypt_blob(self.keys.k_name, base64.b64decode(item["enc_name_b64"]), item["file_id"].encode()).decode()
            for item in r.json()
        ]
