# API

Coordinator (all `/v1/*` except register/params/login require
`Authorization: Bearer <session_token>`):

| Method & path | Purpose |
|---|---|
| `POST /v1/auth/register` | `{user_id, kdf_salt_b64, kdf_iters, auth_key_b64}` |
| `GET /v1/auth/params/{user_id}` | returns `kdf_salt_b64`, `kdf_iters` |
| `POST /v1/auth/login` | `{user_id, auth_key_b64}` → session token |
| `POST /v1/files` | `{file_id, enc_name_b64, enc_meta_b64, tokens[], blob_b64}`; header `X-Storage-Mode: replication\|erasure` |
| `GET /v1/files/{file_id}` | ciphertext + encrypted metadata |
| `GET /v1/files` | list own files |
| `DELETE /v1/files/{file_id}` | delete file, index entries, and units |
| `POST /v1/search` | `{token}` → matching files |
| `GET/POST /admin/nodes`, `DELETE /admin/nodes/{id}` | membership |
| `GET /admin/ring`, `POST /admin/repair/run`, `GET /admin/health` | ring, repair, health |

Storage node: `PUT/GET/HEAD/DELETE /blobs/{key}` (header `X-Checksum`),
`GET /blobs`, `GET /health`. Blob keys: `{file_id}.r{idx}` (replication),
`{file_id}.s{idx}` (erasure, with a JSON shard header).
