import base64
import time

from fastapi.testclient import TestClient

from encstore.client.crypto import decrypt_blob, derive_keys, encrypt_blob
from encstore.client.keywords import token_for_query, tokens_for_text
from encstore.coordinator.main import create_app
from encstore.coordinator.pool import FakeNodePool

ZONES = {"n1": "z1", "n2": "z1", "n3": "z2", "n4": "z2", "n5": "z3"}


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _setup(tmp_path):
    pool = FakeNodePool()
    app = create_app(f"sqlite:///{tmp_path}/test.db", pool=pool)
    client = TestClient(app)
    for nid, zone in ZONES.items():
        assert client.post("/admin/nodes", json={"node_id": nid, "url": f"http://{nid}:8001", "zone": zone}).status_code == 200
    keys = derive_keys("pw", b"0123456789abcdef", iterations=1000)
    assert client.post("/v1/auth/register", json={
        "user_id": "alice", "kdf_salt_b64": _b64(b"0123456789abcdef"), "kdf_iters": 1000, "auth_key_b64": _b64(keys.k_auth)}).status_code == 200
    token = client.post("/v1/auth/login", json={"user_id": "alice", "auth_key_b64": _b64(keys.k_auth)}).json()["session_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client, pool, keys, app


def _upload(client, keys, mode):
    file_id = f"file-{mode}"
    aad = file_id.encode()
    data = b"cloud storage failure injection notes"
    r = client.post("/v1/files", headers={"x-storage-mode": mode}, json={
        "file_id": file_id,
        "enc_name_b64": _b64(encrypt_blob(keys.k_name, b"notes.txt", aad)),
        "enc_meta_b64": _b64(encrypt_blob(keys.k_name, b"{}", aad)),
        "tokens": tokens_for_text(keys.k_search, data.decode()),
        "blob_b64": _b64(encrypt_blob(keys.k_enc, data, aad)),
    })
    assert r.status_code == 200, r.text
    return file_id, data


def test_encrypted_roundtrip_both_modes(tmp_path):
    client, pool, keys, _app = _setup(tmp_path)
    for mode in ("replication", "erasure"):
        file_id, data = _upload(client, keys, mode)
        # Server-side storage must not contain plaintext or keywords.
        stored = b"".join(pool.data.values())
        assert b"failure injection" not in stored and b"notes.txt" not in stored
        # Search by token, then download and decrypt.
        found = client.post("/v1/search", json={"token": token_for_query(keys.k_search, "cloud")}).json()
        assert any(f["file_id"] == file_id for f in found)
        body = client.get(f"/v1/files/{file_id}").json()
        assert decrypt_blob(keys.k_enc, base64.b64decode(body["blob_b64"]), file_id.encode()) == data


def test_upload_progress_and_placements_report_nodes(tmp_path):
    client, _pool, keys, _app = _setup(tmp_path)
    erasure_id, _data = _upload(client, keys, "erasure")
    progress = client.get(f"/v1/uploads/{erasure_id}/progress")
    assert progress.status_code == 200
    body = progress.json()
    assert body["state"] == "complete"
    assert body["required_units"] == 5
    assert body["acks"] == 5
    assert len(body["placements"]) == 5
    assert all(p["stored"] for p in body["placements"])
    assert {p["node_id"] for p in body["placements"]} == set(ZONES)

    placements = client.get(f"/v1/files/{erasure_id}/placements")
    assert placements.status_code == 200
    assert placements.json()["placements"] == body["placements"]

    replication_id, _data = _upload(client, keys, "replication")
    replication = client.get(f"/v1/files/{replication_id}/placements").json()
    assert replication["required_units"] == 3
    assert replication["acks"] == 3
    assert len(replication["placements"]) == 3


def test_admin_dashboard_and_ciphertext_preview_show_no_plaintext(tmp_path):
    client, _pool, keys, _app = _setup(tmp_path)
    file_id, data = _upload(client, keys, "erasure")

    dashboard = client.get("/admin/dashboard")
    assert dashboard.status_code == 200
    body = dashboard.json()
    assert body["summary"]["files"] == 1
    assert body["summary"]["nodes_live"] == 5
    assert body["auto_repair"]["enabled"] is True
    assert body["files"][0]["file_id"] == file_id
    assert body["files"][0]["token_count"] > 0
    assert "notes.txt" not in str(body)
    assert "failure injection" not in str(body)

    preview = client.get(f"/admin/files/{file_id}/ciphertext-preview")
    assert preview.status_code == 200
    preview_body = preview.json()
    assert preview_body["unit"]["stored"] is True
    assert preview_body["unit_size"] > 0
    assert preview_body["hex_preview"]
    assert "notes.txt" not in str(preview_body)
    assert "failure injection" not in str(preview_body)
    assert data.decode() not in str(preview_body)


def test_reads_survive_node_loss_and_repair_restores(tmp_path):
    client, pool, keys, _app = _setup(tmp_path)
    file_id, data = _upload(client, keys, "erasure")
    pool.down = {"n1", "n3"}
    body = client.get(f"/v1/files/{file_id}")
    assert body.status_code == 200
    assert decrypt_blob(keys.k_enc, base64.b64decode(body.json()["blob_b64"]), file_id.encode()) == data


def test_repair_run_detects_down_node_and_restores_replication(tmp_path):
    client, pool, keys, app = _setup(tmp_path)
    file_id, data = _upload(client, keys, "replication")
    placements = app.state.db.get_placements(file_id)
    pool.down = {placements[0].node_id}
    result = client.post("/admin/repair/run").json()
    assert result["units_repaired"] >= 1
    assert app.state.db.get_file(file_id)["state"] == "complete"
    body = client.get(f"/v1/files/{file_id}")
    assert body.status_code == 200
    assert decrypt_blob(keys.k_enc, base64.b64decode(body.json()["blob_b64"]), file_id.encode()) == data


def test_auto_repair_restores_replication_without_manual_call(tmp_path):
    pool = FakeNodePool()
    app = create_app(
        f"sqlite:///{tmp_path}/auto.db",
        pool=pool,
        auto_repair_enabled=True,
        auto_repair_interval_s=0.05,
    )
    with TestClient(app) as client:
        for nid, zone in ZONES.items():
            assert client.post("/admin/nodes", json={"node_id": nid, "url": f"http://{nid}:8001", "zone": zone}).status_code == 200
        keys = derive_keys("pw", b"0123456789abcdef", iterations=1000)
        assert client.post("/v1/auth/register", json={
            "user_id": "alice", "kdf_salt_b64": _b64(b"0123456789abcdef"), "kdf_iters": 1000, "auth_key_b64": _b64(keys.k_auth)}).status_code == 200
        token = client.post("/v1/auth/login", json={"user_id": "alice", "auth_key_b64": _b64(keys.k_auth)}).json()["session_token"]
        client.headers["Authorization"] = f"Bearer {token}"

        file_id, data = _upload(client, keys, "replication")
        placements = app.state.db.get_placements(file_id)
        down = {placements[0].node_id, placements[1].node_id}
        pool.down = down

        repaired = False
        deadline = time.time() + 5
        while time.time() < deadline:
            dashboard = client.get("/admin/dashboard").json()
            current = dashboard["files"][0]["placements"]
            last = dashboard["auto_repair"]["last_result"] or {}
            if last.get("units_repaired", 0) >= 2 and all(p["stored"] and p["node_id"] not in down for p in current):
                repaired = True
                break
            time.sleep(0.05)

        assert repaired
        body = client.get(f"/v1/files/{file_id}")
        assert body.status_code == 200
        assert decrypt_blob(keys.k_enc, base64.b64decode(body.json()["blob_b64"]), file_id.encode()) == data
