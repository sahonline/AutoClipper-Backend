"""Tes Tahap 6 — rencana publish per platform + konfirmasi + retry."""
import pytest
from fastapi.testclient import TestClient

from app import publish as pub
from app.main import app


def test_validate_platforms_tolak_yang_tidak_dikenal():
    with pytest.raises(ValueError):
        pub.validate_platforms(["instagram"])
    with pytest.raises(ValueError):
        pub.validate_platforms([])
    assert pub.validate_platforms(["tiktok", "tiktok", "facebook"]) == ["tiktok", "facebook"]


def test_build_plan_jalur_utama_bukan_buffer():
    plan = pub.build_plan({"video_title": "V"}, {"hook_title": "HOOK"},
                          ["youtube_shorts", "facebook"], None, 2)
    assert plan[0]["route"] == "studio"
    assert plan[1]["route"] == "page"
    assert all(p["status"] == "ready" for p in plan)
    plan2 = pub.build_plan({"video_title": "V"}, {}, ["tiktok"], "2026-12-14T09:00", None)
    assert plan2[0]["status"] == "scheduled"


def test_buffer_belum_terpasang_tanpa_token(monkeypatch):
    monkeypatch.delenv("BUFFER_ACCESS_TOKEN", raising=False)
    assert pub.buffer_available() is False


def test_publish_endpoints(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setenv("AUTOCLIPPER_DB", str(db))
    with TestClient(app) as client:
        r = client.post("/api/v1/jobs", json={
            "source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "duration_pref": "30s",
        })
        assert r.status_code == 201
        job_id = r.json()["job_id"]

        # Tanpa platform → 422.
        r2 = client.post(f"/api/v1/jobs/{job_id}/publish", json={"platforms": []})
        assert r2.status_code == 422

        # Rencana publish 2 platform.
        r3 = client.post(f"/api/v1/jobs/{job_id}/publish", json={
            "platforms": ["youtube_shorts", "tiktok"], "thumbnail_variant": 2})
        assert r3.status_code == 200
        assert len(r3.json()["plan"]) == 2
        assert r3.json()["buffer_available"] is False

        # Status per platform.
        r4 = client.get(f"/api/v1/jobs/{job_id}/publish")
        assert [p["platform"] for p in r4.json()["platforms"]] == ["youtube_shorts", "tiktok"]
        assert all(p["status"] == "ready" for p in r4.json()["platforms"])

        # Konfirmasi 1 platform tayang.
        r5 = client.post(f"/api/v1/jobs/{job_id}/publish/youtube_shorts/confirm",
                         json={"result_url": "https://youtube.com/shorts/abc"})
        assert r5.status_code == 200
        assert r5.json()["status"] == "published"
        assert r5.json()["result_url"] == "https://youtube.com/shorts/abc"

        # Retry kembalikan ke ready.
        r6 = client.post(f"/api/v1/jobs/{job_id}/publish/youtube_shorts/retry")
        assert r6.status_code == 200
        assert r6.json()["status"] == "ready"

        # Platform tidak dikenal → 422.
        r7 = client.post(f"/api/v1/jobs/{job_id}/publish/instagram/confirm",
                         json={"result_url": "x"})
        assert r7.status_code == 422
