"""Tahap 3 — 5 agent Gemini di backend.

Arsitektur 2 lapis briefing (lihat spek §5 dan MEMORY):
1) SOP permanen: tiap agent punya system prompt sendiri di bawah ini
   (peran, tugas, input, format output JSON, batasan). Ditulis sekali
   saat backend dibangun, bukan per job.
2) Surat tugas otomatis per job: orchestrator (Koordinator) di
   worker.py memanggil agent dengan job_id + link + transkrip +
   output agent sebelumnya + pilihan user. Rizki tidak briefing
   manual tiap job.

Model default: gemini-3.5-flash-lite (dikunci Rizki 12 Des 2026,
500 RPD → ~100 job/hari, 1 job = 5 request). Model bisa diubah
lewat env GEMINI_MODEL. API key HANYA lewat env GEMINI_API_KEY —
tidak pernah ditulis di kode, repo, atau chat. Tanpa key, semua
agent memakai fallback deterministik (Tahap 2b) dan menandainya
dengan jelas di summary, bukan pura-pura hasil LLM.

Panggilan Gemini memakai REST API langsung via httpx (tanpa SDK
tambahan): POST /v1beta/models/{model}:generateContent dengan
header x-goog-api-key.
"""
from __future__ import annotations

import json
import os
import re

import httpx

from .pipeline import CLIP_RANGES, TranscriptLine

DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def model_name() -> str:
    return os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)


def api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def agents_available() -> bool:
    """True bila API key Gemini terpasang di server."""
    return bool(api_key())


# ---------------------------------------------------------------- SOP agent
ANALIS_SOP = """Kamu adalah Analis Momen, agent Auto Clipper untuk kanal klip
gaming FRUNSKY GG (bahasa gaul Jakarta, audiens Indonesia).
Tugas: dari transkrip video, pilih MAKSIMAL 6 momen paling viral
untuk dijadikan klip Shorts.
Aturan:
- Durasi klip mengikuti target: {duration_pref} = {min_s}-{max_s} detik.
- Score virality 1-100 (bukan dari kepadatan kata saja): momen lucu,
  kaget, plot twist, reaksi spontan, dan kalimat yang bisa jadi hook
  nilainya tinggi. Sapaan pembuka ("halo guys", "selamat datang")
  score-nya rendah, jangan dipilih.
- Klip harus berdiri sendiri: penonton yang tidak nonton video asli
  tetap paham momennya.
- Jangan buat 2 klip yang isinya tumpang tindih lebih dari setengah.
- Judul klip: gaya clickbait gaul, maks ~60 karakter, boleh pakai ?!
- Quote: kutipan persis dari transkrip di dalam klip itu.
- Keluaran HARUS JSON valid saja, tanpa teks lain:
{{"candidates": [{{"title": "...", "start_seconds": 0, "end_seconds": 30,
"score": 90, "quote": "...", "reason": "..."}}]}}
Transkrip (detik | teks):
{transcript}
"""

PENULIS_HOOK_SOP = """Kamu adalah Penulis Hook, agent Auto Clipper untuk kanal klip
gaming FRUNSKY GG (bahasa gaul Jakarta).
Tugas: untuk tiap kandidat klip di bawah, tulis judul hook final,
deskripsi pendek, dan tag.
Aturan:
- Judul hook: gaya clickbait gaul, maks ~60 karakter, boleh pakai ?!
  Contoh: "WINDAH JUAL MOBIL EMAS?! LANGSUNG TAJIR $28 RIBU?!"
- Deskripsi: 1-2 kalimat, gaya santai, tanpa spoiler berlebihan.
- Tag: 5-8 tag, dipisah koma, tanpa #.
- Keluaran HARUS JSON valid saja, tanpa teks lain:
{{"hooks": [{{"candidate_id": "...", "hook_title": "...",
"description": "...", "tags": "..."}}]}}
Judul video asli: {video_title}
Kandidat:
{candidates}
"""

EDITOR_SOP = """Kamu adalah Editor, agent Auto Clipper untuk klip vertikal 9:16.
Tugas: untuk klip yang dipilih user, sarankan setting render.
Aturan:
- streamer_layout: pilih "split_top_cam" (facecam atas, gameplay
  bawah) bila ada facecam, "full_gameplay" bila tidak, "split_bottom_cam"
  bila facecam di bawah lebih natural.
- subtitle_style: "viral_pop" untuk momen lucu/kaget, "clean" untuk
  momen serius, "neon" untuk momen dramatis.
- watermark: true.
- notes: 1 kalimat alasan singkat.
- Keluaran HARUS JSON valid saja, tanpa teks lain:
{{"layout": "split_top_cam", "subtitle_style": "viral_pop",
"watermark": true, "notes": "..."}}
Klip terpilih:
{candidates}
Setting user saat ini: {settings}
"""

QC_SOP = """Kamu adalah QC / Uploader, agent Auto Clipper.
Tugas: cek kandidat klip sebelum render/publish.
Aturan:
- Tandai masalah: durasi di luar target, judul tidak nyambung dengan
  quote, momen tidak berdiri sendiri, atau score terlalu tinggi
  untuk momen biasa.
- ok: true hanya bila tidak ada masalah serius.
- Keluaran HARUS JSON valid saja, tanpa teks lain:
{{"ok": true, "issues": ["..."], "publish_ready": true}}
Kandidat:
{candidates}
"""


def _gemini_client(timeout: float) -> httpx.Client:
    """Client httpx untuk Gemini.

    Proxy HARUS diteruskan eksplisit: httpx gagal mem-parse NO_PROXY
    bawaan VM ini (berisi alamat IPv6 dalam kurung, mis. [::1]) dan
    melempar InvalidURL sebelum request sempat keluar (ditemukan di
    uji live Tahap 7 — agent selalu jatuh ke fallback). Proxy eksplisit
    membuat httpx tidak lagi membaca proxy dari env. trust_env tetap
    True (default) supaya httpx tetap membaca SSL_CERT_FILE env yang
    berisi CA proxy VM — bila dimatikan, verifikasi sertifikat gagal."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    kwargs: dict = {"timeout": timeout}
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


def call_gemini(prompt: str, timeout: float = 60.0) -> str:
    """Satu request ke Gemini, kembalikan teks mentah. Raise bila gagal."""
    key = api_key()
    if not key:
        raise RuntimeError("GEMINI_API_KEY belum dipasang di server")
    url = GEMINI_URL.format(model=model_name())
    with _gemini_client(timeout) as client:
        resp = client.post(
            url,
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": 0.7,
                    "maxOutputTokens": 4096,
                },
            },
        )
    resp.raise_for_status()
    data = resp.json()
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Respons Gemini tidak terduga: {str(data)[:300]}") from exc


def extract_json(text: str) -> dict:
    """Ambil JSON dari teks LLM (boleh dibungkus ```json ... ```)."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Tidak ada JSON di respons LLM")
    return json.loads(cleaned[start:end + 1])


def normalize_candidates(raw: list[dict], duration_pref: str) -> list[dict]:
    """Validasi + penalti deterministik ala spek §2.5, dipakai untuk
    hasil LLM maupun fallback: clamp score, buang range tidak valid,
    dedup overlap >= 0,5, urutkan by score, maks 6."""
    min_s, max_s, _ = CLIP_RANGES.get(duration_pref, CLIP_RANGES["30s"])
    out: list[dict] = []
    for c in raw:
        try:
            start = int(c["start_seconds"])
            end = int(c["end_seconds"])
            score = int(c["score"])
        except (KeyError, TypeError, ValueError):
            continue
        dur = end - start
        if dur < min_s or dur > max_s or start < 0:
            continue
        score = max(1, min(100, score))
        title = str(c.get("title", "MOMEN MENARIK")).strip().upper()[:80] or "MOMEN MENARIK"
        quote = str(c.get("quote", "")).strip()
        # Penalti spek: sapaan pembuka bukan momen viral.
        if quote.lower().startswith(("halo", "selamat datang", "hai guys", "assalamu")):
            score = max(1, score - 25)
        out.append({
            "title": title, "start_seconds": start, "end_seconds": end,
            "score": score, "quote": quote,
        })
    out.sort(key=lambda w: w["score"], reverse=True)
    kept: list[dict] = []
    for w in out:
        overlap = False
        for k in kept:
            inter = min(w["end_seconds"], k["end_seconds"]) - max(w["start_seconds"], k["start_seconds"])
            if inter > 0 and inter / min(w["end_seconds"] - w["start_seconds"],
                                         k["end_seconds"] - k["start_seconds"]) >= 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(w)
        if len(kept) >= 6:
            break
    kept.sort(key=lambda w: w["start_seconds"])
    return kept


def transcript_block(lines: list[TranscriptLine], limit: int = 400) -> str:
    """Transkrip dipadatkan untuk prompt (maks ~400 baris).

    Perbaikan 1 (Tahap 7): bila transkrip lebih panjang dari limit,
    ambil baris secara MERATA di sepanjang durasi (stride), bukan
    400 baris pertama saja — supaya Analis Momen (LLM) melihat
    seluruh video, bukan hanya menit-menit awal."""
    if len(lines) <= limit:
        picked = lines
    else:
        step = len(lines) / limit
        picked = [lines[int(i * step)] for i in range(limit)]
    return "\n".join(f"{int(ln.start)} | {ln.text}" for ln in picked)


def analis_momen(lines: list[TranscriptLine], duration_pref: str) -> list[dict]:
    """Agent Analis Momen (LLM). Raise bila LLM gagal — pemanggil
    yang memutuskan fallback."""
    min_s, max_s, _ = CLIP_RANGES.get(duration_pref, CLIP_RANGES["30s"])
    prompt = ANALIS_SOP.format(
        duration_pref=duration_pref, min_s=min_s, max_s=max_s,
        transcript=transcript_block(lines),
    )
    data = extract_json(call_gemini(prompt))
    return normalize_candidates(data.get("candidates", []), duration_pref)


def penulis_hook(candidates: list[dict], video_title: str) -> list[dict]:
    """Agent Penulis Hook (LLM). Kembalikan list hook per kandidat."""
    cand_text = "\n".join(
        f"{i+1}. id={c.get('id', i+1)} | {c['start_seconds']}-{c['end_seconds']}s "
        f"score {c['score']} | {c['title']} | quote: {c['quote']}"
        for i, c in enumerate(candidates)
    )
    prompt = PENULIS_HOOK_SOP.format(video_title=video_title or "-", candidates=cand_text)
    data = extract_json(call_gemini(prompt))
    hooks = data.get("hooks", [])
    out = []
    for h in hooks:
        out.append({
            "candidate_id": str(h.get("candidate_id", "")),
            "hook_title": str(h.get("hook_title", ""))[:80],
            "description": str(h.get("description", "")),
            "tags": str(h.get("tags", "")),
        })
    return out


def editor_saran(candidates: list[dict], settings: dict) -> dict:
    """Agent Editor (LLM) — saran layout/subtitle untuk klip terpilih."""
    cand_text = "\n".join(
        f"{c['start_seconds']}-{c['end_seconds']}s | {c['title']} | {c['quote']}"
        for c in candidates
    )
    prompt = EDITOR_SOP.format(candidates=cand_text or "-", settings=json.dumps(settings))
    data = extract_json(call_gemini(prompt))
    return {
        "layout": str(data.get("layout", "split_top_cam")),
        "subtitle_style": str(data.get("subtitle_style", "viral_pop")),
        "watermark": bool(data.get("watermark", True)),
        "notes": str(data.get("notes", "")),
    }


def qc_check(candidates: list[dict]) -> dict:
    """Agent QC (LLM) — cek kandidat sebelum render/publish."""
    cand_text = "\n".join(
        f"{c['start_seconds']}-{c['end_seconds']}s | score {c['score']} | "
        f"{c['title']} | quote: {c['quote']}"
        for c in candidates
    )
    prompt = QC_SOP.format(candidates=cand_text or "-")
    data = extract_json(call_gemini(prompt))
    return {
        "ok": bool(data.get("ok", True)),
        "issues": [str(i) for i in data.get("issues", [])],
        "publish_ready": bool(data.get("publish_ready", True)),
    }
