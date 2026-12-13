"""Tes API Tahap 2a dengan database SQLite sementara."""
import os
import tempfile

os.environ["AUTOCLIPPER_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

LINK = "https://www.youtube.com/watch?v=contoh123"


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_create_and_get_job():
    r = client.post("/api/v1/jobs", json={"source_url": LINK, "duration_pref": "30s"})
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "queued"
    assert job["progress"] == 0
    assert len(job["agents"]) == 5
    assert job["agents"][0]["name"] == "Koordinator"
    assert job["agents"][4]["name"] == "QC / Uploader"

    r2 = client.get(f"/api/v1/jobs/{job['job_id']}")
    assert r2.status_code == 200
    assert r2.json()["job_id"] == job["job_id"]


def test_candidates_are_sample_and_selectable():
    job = client.post("/api/v1/jobs", json={"source_url": LINK}).json()
    r = client.get(f"/api/v1/jobs/{job['job_id']}/candidates")
    assert r.status_code == 200
    candidates = r.json()
    assert len(candidates) == 6
    assert candidates[0]["score"] == 92
    assert all(c["is_sample"] for c in candidates)

    chosen = [candidates[0]["id"], candidates[2]["id"]]
    r2 = client.post(
        f"/api/v1/jobs/{job['job_id']}/select",
        json={"selected_clip_ids": chosen, "editor_settings": {"hook_title": "TES HOOK"}},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "selected"

    r3 = client.get(f"/api/v1/jobs/{job['job_id']}/candidates")
    selected = [c for c in r3.json() if c["selected"]]
    assert len(selected) == 2

    r4 = client.get(f"/api/v1/jobs/{job['job_id']}/editor-settings")
    assert r4.json()["hook_title"] == "TES HOOK"


def test_invalid_duration_rejected():
    r = client.post("/api/v1/jobs", json={"source_url": LINK, "duration_pref": "99s"})
    assert r.status_code == 422


def test_unknown_job_404():
    assert client.get("/api/v1/jobs/job_tidakada").status_code == 404
    assert client.post("/api/v1/jobs/job_tidakada/cancel").status_code == 404


def test_cancel_and_render_stub():
    job = client.post("/api/v1/jobs", json={"source_url": LINK}).json()
    r = client.post(f"/api/v1/jobs/{job['job_id']}/render")
    assert r.status_code == 200
    assert r.json()["status"] == "rendering"
    r2 = client.post(f"/api/v1/jobs/{job['job_id']}/cancel")
    assert r2.json()["status"] == "cancelled"
