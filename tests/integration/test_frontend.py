from fastapi.testclient import TestClient

from encstore.coordinator.main import create_app
from encstore.coordinator.pool import FakeNodePool


def test_frontend_is_served(tmp_path):
    app = create_app(f"sqlite:///{tmp_path}/test.db", pool=FakeNodePool())
    client = TestClient(app)

    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307
    assert root.headers["location"] == "/ui/"

    page = client.get("/ui/")
    assert page.status_code == 200
    assert "Crypto Drive" in page.text
    assert "Encrypt and upload" in page.text
    assert "Storage node upload" in page.text

    script = client.get("/ui/app.js")
    assert script.status_code == 200
    assert "deriveKeys" in script.text
    assert "encstore/search/v1" in script.text
    assert "renderUploadProgress" in script.text
    assert "/progress" in script.text
    assert "Uploaded to all required nodes" in script.text

    admin_page = client.get("/ui/admin.html")
    assert admin_page.status_code == 200
    assert "Coordinator View" in admin_page.text
    assert "Ciphertext proof" in admin_page.text
    assert "Run repair now" in admin_page.text
    assert "Auto repair status" in admin_page.text

    admin_script = client.get("/ui/admin.js")
    assert admin_script.status_code == 200
    assert "/admin/dashboard" in admin_script.text
    assert "ciphertext-preview" in admin_script.text
    assert "renderAutoRepair" in admin_script.text
    assert "/admin/repair/run" in admin_script.text
