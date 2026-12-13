"""Tes pipeline Tahap 2b — tanpa jaringan, tanpa LLM."""
from app.pipeline import (
    TranscriptLine, build_video_filter, detect_facecam_box, encode_clip,
    extract_video_id, synthesize_candidates, tidy_fallback_title,
)


def _lines(n=60):
    # 60 baris, masing-masing 5 detik, 8 kata — total 300 detik.
    return [
        TranscriptLine(start=i * 5.0, end=i * 5.0 + 5.0,
                       text=f"kata satu dua tiga empat lima enam tujuh {i}")
        for i in range(n)
    ]


def test_extract_video_id():
    assert extract_video_id("https://www.youtube.com/watch?v=abc123XYZ-_") == "abc123XYZ-_"
    assert extract_video_id("https://youtu.be/abc123XYZ-_") == "abc123XYZ-_"
    assert extract_video_id("https://www.youtube.com/shorts/k0-r8Ih3k24") == "k0-r8Ih3k24"
    assert extract_video_id("https://example.com/bukan-video") is None


def test_synthesize_returns_up_to_6_sorted_by_start():
    cands = synthesize_candidates(_lines(), "30s", target_count=6)
    assert 1 <= len(cands) <= 6
    starts = [c["start_seconds"] for c in cands]
    assert starts == sorted(starts)
    for c in cands:
        assert 20 <= c["end_seconds"] - c["start_seconds"] <= 48
        assert 40 <= c["score"] <= 100


def test_synthesize_empty_transcript_returns_empty():
    assert synthesize_candidates([], "30s") == []


def test_synthesize_memindai_seluruh_transkrip():
    # Perbaikan 1: video 36:49 (2209 detik) — kandidat harus tersebar
    # di sepanjang durasi, bukan hanya 5 menit pertama (dulu jendela
    # dibatasi 18 buah ~4,5 menit).
    # Paruh akhir lebih padat kata -> score lebih tinggi, jadi bila
    # pemindaian benar-benar mencapai akhir, kandidat teratas ada di sana.
    lines = [
        TranscriptLine(start=i * 5.0, end=i * 5.0 + 5.0,
                       text=("kata satu dua tiga empat lima enam tujuh "
                             f"{i} delapan sembilan sepuluh sebelas dua belas "
                             "tiga belas empat belas lima belas enam belas "
                             "tujuh belas delapan belas sembilan belas dua puluh")
                       if i >= 200 else
                       f"kata satu dua tiga empat lima enam tujuh {i}")
        for i in range(442)  # 2210 detik
    ]
    cands = synthesize_candidates(lines, "30s", target_count=6)
    assert 1 <= len(cands) <= 6
    assert max(c["start_seconds"] for c in cands) > 1000
    assert max(c["start_seconds"] for c in cands) - min(
        c["start_seconds"] for c in cands) >= 100


def test_tidy_fallback_title_kalimat_utuh():
    # Perbaikan 2: jangan potong di tengah kata/kalimat.
    assert tidy_fallback_title("Kita absen terlebih dahulu. Ada naf, guys.") == \
        "KITA ABSEN TERLEBIH DAHULU"
    assert tidy_fallback_title("") == "MOMEN MENARIK"
    assert tidy_fallback_title("Halo guys, selamat datang di stream,") == \
        "HALO GUYS, SELAMAT DATANG DI STREAM"


def test_tidy_fallback_title_dipotong_di_batas_kata():
    # 71 karakter -> potong di batas kata terakhir, jangan memenggal "b...".
    title = tidy_fallback_title("a" * 30 + " " + "b" * 40, limit=60)
    assert title == "A" * 30


def test_synthesize_no_overlap_over_half():
    cands = synthesize_candidates(_lines(), "30s", target_count=6)
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            inter = min(a["end_seconds"], b["end_seconds"]) - max(a["start_seconds"], b["start_seconds"])
            if inter > 0:
                ratio = inter / min(a["end_seconds"] - a["start_seconds"],
                                    b["end_seconds"] - b["start_seconds"])
                assert ratio < 0.5


def test_build_video_filter_split_dan_full():
    # Perbaikan 3: ada kotak facecam -> vstack split; tanpa kotak -> lama.
    split = build_video_filter({"x": 1400, "y": 40, "w": 480, "h": 270})
    assert "vstack" in split and "crop=480:270:1400:40" in split
    assert "1080:768" in split and "1080:1152" in split
    full = build_video_filter(None)
    assert "vstack" not in full and "1080:1920" in full


def _video_sintetis(path, dur=5):
    import subprocess
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
         f"testsrc=size=1280x720:rate=30:duration={dur}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", str(path)],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-300:]


def _probe(path):
    import json, subprocess
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60)
    data = json.loads(proc.stdout)
    return (data["streams"][0]["width"], data["streams"][0]["height"],
            float(data["format"]["duration"]))


def test_region_is_static_menolak_gambar_diam():
    # Perbaikan deteksi Tahap 7: avatar halaman browser yang diam
    # (piksel identik) harus ditolak; wajah hidup (ada noise/gerak)
    # harus diterima.
    import numpy as np
    from app.pipeline import _region_is_static
    base = np.random.randint(0, 255, (100, 100), dtype=np.uint8)
    statis = [base.copy() for _ in range(4)]
    assert _region_is_static(statis, 0.5, 0.5, 0.4, 0.4, 100, 100) is True
    hidup = [np.clip(base.astype(int) + np.random.randint(-8, 9, (100, 100)),
                     0, 255).astype(np.uint8) for _ in range(4)]
    assert _region_is_static(hidup, 0.5, 0.5, 0.4, 0.4, 100, 100) is False


def test_detect_facecam_tidak_ada_di_video_sintetis(tmp_path):
    # testsrc tidak punya wajah -> None, render harus fallback full-frame.
    src = tmp_path / "src.mp4"
    _video_sintetis(src)
    assert detect_facecam_box(str(src), 5) is None


def test_encode_clip_split_dan_full_frame(tmp_path):
    # Encode video sintetis 5 detik: paksa kotak facecam (split) dan
    # tanpa kotak (full-frame) — keduanya harus 1080x1920, ~5 detik.
    src = tmp_path / "src.mp4"
    _video_sintetis(src)
    out_split = tmp_path / "split.mp4"
    res = encode_clip(str(src), 0, 5, str(out_split),
                      {"x": 700, "y": 40, "w": 480, "h": 270})
    assert res["layout"] == "split_top_cam"
    w, h, d = _probe(out_split)
    assert (w, h) == (1080, 1920) and abs(d - 5.0) < 0.2
    out_full = tmp_path / "full.mp4"
    res = encode_clip(str(src), 0, 5, str(out_full), None)
    assert res["layout"] == "full_frame"
    w, h, d = _probe(out_full)
    assert (w, h) == (1080, 1920) and abs(d - 5.0) < 0.2
