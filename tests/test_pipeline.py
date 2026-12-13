"""Tes pipeline Tahap 2b — tanpa jaringan, tanpa LLM."""
from app.pipeline import TranscriptLine, extract_video_id, synthesize_candidates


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


def test_synthesize_no_overlap_over_half():
    cands = synthesize_candidates(_lines(), "30s", target_count=6)
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            inter = min(a["end_seconds"], b["end_seconds"]) - max(a["start_seconds"], b["start_seconds"])
            if inter > 0:
                ratio = inter / min(a["end_seconds"] - a["start_seconds"],
                                    b["end_seconds"] - b["start_seconds"])
                assert ratio < 0.5
