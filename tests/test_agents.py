"""Tes Tahap 3 — murni, tanpa jaringan / tanpa API key."""
import os

from app import agents
from app.pipeline import TranscriptLine


def test_extract_json_dari_fence_markdown():
    data = agents.extract_json('```json\n{"ok": true, "issues": []}\n```')
    assert data == {"ok": True, "issues": []}


def test_extract_json_teks_biasa():
    assert agents.extract_json('{"a": 1}') == {"a": 1}


def test_normalize_clamp_score_dan_buang_durasi_tidak_valid():
    raw = [
        {"title": "A", "start_seconds": 0, "end_seconds": 30, "score": 150, "quote": "x"},
        {"title": "B", "start_seconds": 100, "end_seconds": 105, "score": 90, "quote": "y"},  # 5 detik, di bawah min 30s
        {"title": "C", "start_seconds": 200, "end_seconds": 230, "score": 80, "quote": "z"},
    ]
    out = agents.normalize_candidates(raw, "30s")
    assert len(out) == 2
    assert out[0]["score"] == 100  # di-clamp dari 150
    assert all(20 <= c["end_seconds"] - c["start_seconds"] <= 48 for c in out)


def test_normalize_dedup_overlap():
    raw = [
        {"title": "A", "start_seconds": 0, "end_seconds": 30, "score": 90, "quote": "x"},
        {"title": "B", "start_seconds": 10, "end_seconds": 40, "score": 85, "quote": "y"},  # overlap 20/30 > 0,5
        {"title": "C", "start_seconds": 100, "end_seconds": 130, "score": 80, "quote": "z"},
    ]
    out = agents.normalize_candidates(raw, "30s")
    assert [c["title"] for c in out] == ["A", "C"]


def test_normalize_penalti_sapaan_pembuka():
    raw = [{"title": "A", "start_seconds": 0, "end_seconds": 30, "score": 90,
            "quote": "Halo guys selamat datang"}]
    out = agents.normalize_candidates(raw, "30s")
    assert out[0]["score"] == 65  # 90 - 25


def test_agents_tidak_tersedia_tanpa_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert agents.agents_available() is False
    assert agents.model_name() == "gemini-3.5-flash-lite"


def test_model_default_bisa_diubah_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    assert agents.model_name() == "gemini-3.8-flash"


def test_gemini_client_tahan_no_proxy_ipv6(monkeypatch):
    # Regresi Tahap 7: NO_PROXY VM berisi "[::1]" — httpx.Client()
    # polos melempar InvalidURL saat membangun mounts dari env.
    # Dengan proxy eksplisit, client harus terbentuk tanpa error.
    monkeypatch.setenv("NO_PROXY", "[::1],localhost")
    monkeypatch.setenv("no_proxy", "[::1],localhost")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy:3128")
    client = agents._gemini_client(10)
    client.close()


def test_transcript_block_dibatasi():
    # Perbaikan 1: 500 baris -> 400 baris, tapi diambil MERATA ke
    # seluruh durasi (stride), bukan 400 baris pertama saja.
    lines = [TranscriptLine(start=float(i), end=float(i + 1), text=f"kata {i}") for i in range(500)]
    block = agents.transcript_block(lines)
    assert block.count("\n") == 399  # 400 baris
    assert "kata 0" in block and "kata 498" in block  # awal DAN akhir tercakup


def test_transcript_block_mencakup_seluruh_video_panjang():
    # Transkrip video 36:49 (2209 baris 1 detik) -> block tetap 400
    # baris, tapi awal, tengah, dan akhir semuanya terwakili.
    lines = [TranscriptLine(start=float(i), end=float(i + 1), text=f"kata {i}")
             for i in range(2209)]
    block = agents.transcript_block(lines)
    assert block.count("\n") == 399
    assert "0 | kata 0" in block
    assert "1104 | kata 1104" in block  # tengah video terwakili
    assert "2203 | kata 2203" in block  # akhir video terwakili
