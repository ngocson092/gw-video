"""Bài thử với GenWay giả (fake_genway.py): không gọi GenWay thật, không tốn credit."""

import stat

import fake_genway
import pytest
from fastapi.testclient import TestClient

import genway
import server

JPEG = b"\xff\xd8\xff\xe0anh-thu"


@pytest.fixture(scope="module")
def remote():
    return fake_genway.start()


@pytest.fixture
def app(remote, tmp_path, monkeypatch):
    fake_genway.reset()
    monkeypatch.delenv("GENWAY_API_KEY", raising=False)
    monkeypatch.setattr(genway, "BASE_URL", remote["base"])
    monkeypatch.setattr(genway, "KEY_FILE", tmp_path / "data" / "key.json")
    return TestClient(server.app)


@pytest.fixture
def ready(app):
    assert app.put("/api/key", json={"key": fake_genway.KEY}).status_code == 200
    return app


def body(prompt="Voi đi qua hồ nước", request_id="gv-00000001", **more):
    return {"model": "muse-video", "prompt": prompt, "output": {"durationS": 5, "aspect": "16:9"}, "request_id": request_id, **more}


def test_key_is_checked_before_saving_and_never_returned(app):
    assert app.get("/api/account").json()["code"] == "no_key"
    assert app.put("/api/key", json={"key": "sai"}).json()["code"] == "invalid_api_key"
    assert not genway.KEY_FILE.exists()
    r = app.put("/api/key", json={"key": f" {fake_genway.KEY}\n"})
    assert r.json()["credits"] == 1000 and fake_genway.KEY not in r.text
    assert stat.S_IMODE(genway.KEY_FILE.stat().st_mode) == 0o600
    assert app.get("/api/account").status_code == 200


def test_models(ready):
    models = {m["id"]: m for m in ready.get("/api/models").json()}
    assert "muse-image" not in models
    assert models["muse-video"]["max_references"] == 20 and models["veo-3.1-lite"]["max_references"] == 0
    assert models["grok-video-1.5"]["options"]["resolution"] == {"values": ["480p", "720p", "1080p"], "default": "480p"}
    assert not models["kling-3.0"]["active"]


def test_create_with_reference_follow_and_download(ready, remote):
    up = ready.post("/api/uploads", files={"file": ("voi.jpg", JPEG, "image/jpeg")}).json()
    quoted = ready.post("/api/quote", json={"model": "muse-video", "output": {"durationS": 5}, "references": 1}).json()["credits"]
    job = ready.post("/api/jobs", json=body("@Image1 uống nước", references=[up["id"]])).json()
    assert remote["creates"][0]["references"] == [{"role": "reference", "uploadId": up["id"]}]
    assert job["status"] == "queued" and job["credits"] == quoted == 2
    assert ready.get(f"/api/jobs/{job['id']}").json()["status"] == "running"
    done = ready.get(f"/api/jobs/{job['id']}").json()
    assert done["status"] == "succeeded" and done["video"]["url"] and done["references"][0]["id"] == up["id"]
    r = ready.get(f"/api/jobs/{job['id']}/download")
    assert r.content[4:8] == b"ftyp" and "attachment" in r.headers["content-disposition"]
    assert remote["file_auth"] == [False]   # API key không gửi tới CDN


def test_resend_after_lost_reply_is_not_charged_twice(ready, remote):
    remote["lose_reply"] = 1
    r = ready.post("/api/jobs", json=body())
    assert r.status_code == 500 and r.json()["uncertain"]
    assert ready.post("/api/jobs", json=body()).status_code == 201
    assert len(remote["jobs"]) == 1 and remote["credits"] == 999


def test_errors_in_vietnamese(ready, remote):
    job = ready.post("/api/jobs", json=body("BLOCKVIDEO")).json()
    for _ in range(2):
        job = ready.get(f"/api/jobs/{job['id']}").json()
    assert job["status"] == "failed" and "chính sách" in job["error"]
    remote["credits"] = 0
    r = ready.post("/api/jobs", json=body(request_id="gv-00000002")).json()
    assert r["message"].startswith("Không đủ credit: cần 1, còn 0") and not r["uncertain"]


def test_list_pages_and_hides_images(ready):
    ids = [ready.post("/api/jobs", json=body(f"cảnh {i}", f"gv-0000000{i}")).json()["id"] for i in range(3)]
    ready.post("/api/jobs", json={"model": "muse-image", "prompt": "ảnh", "request_id": "gv-00000009"})
    first = ready.get("/api/jobs?limit=2").json()
    assert [j["id"] for j in first["jobs"]] == [ids[2]] and first["cursor"]
    second = ready.get("/api/jobs", params={"limit": 2, "cursor": first["cursor"]}).json()
    assert [j["id"] for j in second["jobs"]] == [ids[1], ids[0]] and second["cursor"] is None


def test_rejects_non_images_and_other_sites(ready, remote):
    assert ready.post("/api/uploads", files={"file": ("a.jpg", b"<svg/>", "image/jpeg")}).status_code == 400
    assert ready.post("/api/jobs", json=body(), headers={"Origin": "https://evil.example"}).status_code == 403
    assert ready.get("/api/jobs", headers={"Host": "evil.example"}).status_code == 403
    assert not remote["creates"]
