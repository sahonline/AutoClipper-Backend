"""Tahap 2b — adapter pipeline Cheat Clip PRO (versi backend).

Yang dipakai ulang dari source Cheat Clip PRO (lihat spek §2):
- yt-dlp untuk metadata + download segmen (format batas 1080p,
  --download-sections + --force-keyframes-at-cuts, validasi range).
- Caption YouTube dulu, Whisper belakangan (§2.4) — di backend ini
  Whisper belum terpasang (butuh torch, berat di VM), jadi bila
  caption tidak ada, transkrip kosong dan analisis memakai fallback.
- Fallback deterministik ala synthesize_fallback_clips (§2.5):
  kandidat dari puncak kepadatan transkrip, BUKAN dari LLM.
  Score di sini 0-100 dari kepadatan kata + panjang, bukan
  virality_score LLM — diberi label jelas di hasil.

Yang TIDAK dipakai ulang mentah di sini (tetap di Cheat Clip PRO
Windows / Tahap 2b lanjutan):
- Render FFmpeg lengkap (ASS karaoke per kata, face tracking,
  encoder NVENC/AMF/QSV, judul PNG emoji). Render di sini hanya
  potong segmen + kanvas 1080x1920 sederhana via FFmpeg CLI.
- LLM Gemini / OpenRouter (Tahap 3, 5 agent).
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass


def _nocert() -> bool:
    """Hanya untuk VM sandbox ini yang jaringannya lewat proxy dengan
    sertifikat self-signed (yt-dlp gagal SSL). Default MATI — di
    server/Windows Rizki nanti verifikasi sertifikat tetap jalan.
    Nyalakan hanya dengan env AUTOCLIPPER_YTDLP_NOCERT=1."""
    return os.environ.get("AUTOCLIPPER_YTDLP_NOCERT") == "1"


@dataclass
class TranscriptLine:
    start: float
    end: float
    text: str


@dataclass
class VideoMeta:
    video_id: str
    title: str
    channel: str | None
    duration: float


def extract_video_id(url: str) -> str | None:
    m = re.search(r"(?:v=|/shorts/|/live/|youtu\.be/)([A-Za-z0-9_-]{6,})", url)
    return m.group(1) if m else None


def fetch_metadata(url: str) -> VideoMeta:
    """Metadata via yt-dlp, tanpa download (skip_download)."""
    import yt_dlp

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15,
        "retries": 1,
        "nocheckcertificate": _nocert(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return VideoMeta(
        video_id=info.get("id", "") or "",
        title=info.get("title", "") or "",
        channel=info.get("channel") or info.get("uploader"),
        duration=float(info.get("duration") or 0),
    )


def fetch_transcript(video_id: str, languages=("id", "en")) -> list[TranscriptLine]:
    """Caption YouTube via youtube-transcript-api (tier caption, §2.4)."""
    from youtube_transcript_api import YouTubeTranscriptApi

    try:
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=list(languages))
    except Exception:
        return []
    lines: list[TranscriptLine] = []
    for seg in fetched:
        lines.append(TranscriptLine(
            start=float(seg.start), end=float(seg.start + seg.duration), text=seg.text.strip(),
        ))
    return [ln for ln in lines if ln.text]


CLIP_RANGES = {
    "15s": (12, 25, 15),
    "30s": (20, 48, 30),
    "60s": (40, 85, 60),
    "auto": (18, 90, 30),
}


def tidy_fallback_title(text: str, limit: int = 60) -> str:
    """Judul fallback yang rapi: ambil kalimat pertama yang utuh
    (bukan potongan 6 kata yang bisa terpotong di tengah kata/kalimat),
    batasi ~60 karakter dengan pemotongan di batas kata, tanpa koma
    atau tanda baca menggantung di ujung."""
    t = (text or "").strip()
    if not t:
        return "MOMEN MENARIK"
    # Kalimat pertama (berhenti di . ! ?). Bila tidak ada pemisah,
    # pakai seluruh teks.
    first = re.split(r"[.!?]+", t, maxsplit=1)[0].strip()
    if not first:
        first = t
    if len(first) > limit:
        cut = first[:limit]
        # Potong di batas kata terakhir agar tidak memenggal kata.
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        first = cut
    first = first.strip().rstrip(",;:—-").strip()
    return first.upper() or "MOMEN MENARIK"


def synthesize_candidates(
    lines: list[TranscriptLine], duration_pref: str, target_count: int = 6,
) -> list[dict]:
    """Fallback deterministik: bagi transkrip jadi jendela, skor dari
    kepadatan kata. Judul dari kalimat pertama yang utuh (tidy).
    Bila tidak ada transkrip sama sekali, kembalikan [] (bukan mengarang).

    Perbaikan 1 (Tahap 7): pindai SELURUH transkrip. Sebelumnya jendela
    dibatasi target_count*3 (=18 jendela, ~4,5 menit pertama saja untuk
    klip 30 detik), jadi video 36 menit hanya dinilai dari awalnya.
    Sekarang semua jendela dinilai, dedup tetap overlap >= 0,5 dan
    hasil akhir tetap maks 6 kandidat."""
    if not lines:
        return []
    min_s, max_s, target_s = CLIP_RANGES.get(duration_pref, CLIP_RANGES["30s"])
    # Jendela berurutan sepanjang target_s, geser setengah jendela.
    step = max(target_s // 2, 10)
    windows: list[dict] = []
    start = int(lines[0].start)
    end_limit = int(lines[-1].end)
    while start < end_limit:
        window_lines = [ln for ln in lines if start <= ln.start < start + target_s]
        if window_lines:
            words = sum(len(ln.text.split()) for ln in window_lines)
            dur = min(target_s, end_limit - start)
            if dur >= min_s:
                # Score: kepadatan kata per detik, dinormalisasi kasar ke 40-95.
                density = words / max(dur, 1)
                score = int(min(95, max(40, 40 + density * 18)))
                windows.append({
                    "title": tidy_fallback_title(window_lines[0].text),
                    "start_seconds": start,
                    "end_seconds": start + dur,
                    "score": score,
                    "quote": window_lines[len(window_lines) // 2].text,
                })
        start += step
    windows.sort(key=lambda w: w["score"], reverse=True)
    # Dedup: buang bila overlap / durasi terpendek >= 0,5 (aturan spek §2.5).
    kept: list[dict] = []
    for w in windows:
        overlap = False
        for k in kept:
            inter = min(w["end_seconds"], k["end_seconds"]) - max(w["start_seconds"], k["start_seconds"])
            if inter > 0 and inter / min(w["end_seconds"] - w["start_seconds"],
                                         k["end_seconds"] - k["start_seconds"]) >= 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(w)
        if len(kept) >= target_count:
            break
    kept.sort(key=lambda w: w["start_seconds"])
    return kept


def _cascade_path():
    """File Haar cascade (dibundel dari source Cheat Clip PRO)."""
    from pathlib import Path
    return Path(__file__).resolve().parent / "cascades" / "haarcascade_frontalface_default.xml"


def probe_video(path: str) -> dict:
    """Lebar, tinggi, durasi video via ffprobe. {} bila gagal."""
    import json
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height",
             "-show_entries", "format=duration",
             "-of", "json", path],
            capture_output=True, text=True, timeout=60)
        data = json.loads(proc.stdout or "{}")
        stream = (data.get("streams") or [{}])[0]
        return {
            "width": int(stream.get("width") or 0),
            "height": int(stream.get("height") or 0),
            "duration": float((data.get("format") or {}).get("duration") or 0),
        }
    except Exception:
        return {}


def _region_is_static(grays: list, mcx: float, mcy: float,
                      mw: float, mh: float, width: int, height: int) -> bool:
    """True bila wilayah wajah nyaris identik di semua frame sample
    (median perbedaan piksel antar frame < 1,0 pada skala 0-255).
    Dipakai untuk menolak avatar/gambar statis di halaman browser."""
    import statistics
    if len(grays) < 3:
        return False
    x0 = max(0, int((mcx - mw / 2) * width))
    y0 = max(0, int((mcy - mh / 2) * height))
    x1 = min(width, int((mcx + mw / 2) * width))
    y1 = min(height, int((mcy + mh / 2) * height))
    if x1 - x0 < 10 or y1 - y0 < 10:
        return False
    try:
        import numpy as np
        crops = [g[y0:y1, x0:x1].astype("float32") for g in grays]
        diffs = []
        for i in range(len(crops)):
            for j in range(i + 1, len(crops)):
                diffs.append(float(np.mean(np.abs(crops[i] - crops[j]))))
        return bool(diffs) and statistics.median(diffs) < 1.0
    except ImportError:
        return False


def _force_16x9_px(bw_rel: float, bh_rel: float, width: int, height: int) -> tuple[float, float]:
    """Paksa kotak (relatif thd lebar/tinggi frame) jadi 16:9 dalam
    satuan PIKSEL. BUG B (Tahap 7): penegakan lama membandingkan
    bw/bh relatif dengan 16/9 — padahal kotak 16:9 dalam piksel pada
    frame 1920x1080 butuh bw/bh relatif = (16/9)x(1080/1920) = 1,0.
    Akibatnya kotak hasil deteksi jadi 3,16:1 (=(16/9)^2) dan wilayah
    atas split diregang vertikal ~7x. Hitung di piksel, kembalikan
    ukuran relatif."""
    bw_px = bw_rel * width
    bh_px = bh_rel * height
    if bw_px / max(bh_px, 0.001) > 16 / 9:
        bh_px = bw_px * 9 / 16
    else:
        bw_px = bh_px * 16 / 9
    return bw_px / width, bh_px / height


def detect_facecam_box(video_path: str, clip_duration: float,
                       samples: int = 5, offset: float = 0.0) -> dict | None:
    """Deteksi kotak facecam dari segmen video (Perbaikan 3).

    Facecam streamer biasanya overlay persegi di salah satu sudut dan
    wajahnya muncul persisten di posisi yang sama di banyak frame.
    Cara: sample beberapa frame, deteksi wajah (Haar cascade OpenCV),
    cari klaster wajah yang muncul >= 3 kali di posisi yang sama,
    lalu perbesar kotak wajah jadi kotak facecam (rasio 16:9).
    Kembalikan {x, y, w, h} dalam piksel sumber, atau None bila tidak
    ditemukan — pemanggil lalu fallback ke full-frame.
    Batasan jujur: ini heuristik. Wajah besar di tengah frame (bukan
    facecam), facecam tanpa wajah terlihat, atau pencahayaan buruk
    bisa membuat deteksi gagal / salah — itulah kenapa ada fallback."""
    try:
        import cv2
    except ImportError:
        return None
    cascade_file = _cascade_path()
    if not cascade_file.exists():
        return None
    import tempfile
    from pathlib import Path

    info = probe_video(video_path)
    width, height = info.get("width") or 0, info.get("height") or 0
    if width <= 0 or height <= 0 or clip_duration <= 0:
        return None
    clf = cv2.CascadeClassifier(str(cascade_file))
    if clf.empty():
        return None
    detections: list[tuple[float, float, float, float]] = []  # cx, cy, w, h (relatif)
    grays: list = []  # frame grayscale per sample, untuk cek statis
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(samples):
            # offset: bila file video adalah VOD penuh (bukan segmen
            # terpotong), sample harus diambil dari segmen kandidat
            # (offset + t), bukan dari detik awal video. Sebelumnya
            # offset selalu 0 sehingga deteksi menganalisis intro.
            t = offset + clip_duration * (0.1 + 0.8 * i / max(samples - 1, 1))
            frame_file = str(Path(tmp) / f"f{i}.jpg")
            proc = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", str(round(t, 2)),
                 "-i", video_path, "-frames:v", "1", "-q:v", "4", frame_file],
                capture_output=True, timeout=60)
            if proc.returncode != 0:
                continue
            img = cv2.imread(frame_file)
            if img is None:
                continue
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            grays.append(gray)
            faces = clf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5,
                                         minSize=(50, 50))
            for (x, y, w, h) in faces:
                detections.append(((x + w / 2) / width, (y + h / 2) / height,
                                   w / width, h / height))
    if not detections:
        return None
    # Klaster: wajah di posisi yang sama (tengah klaster berjarak < 0,12).
    clusters: list[list[tuple[float, float, float, float]]] = []
    for d in detections:
        placed = False
        for cl in clusters:
            mcx = sum(c[0] for c in cl) / len(cl)
            mcy = sum(c[1] for c in cl) / len(cl)
            if abs(d[0] - mcx) < 0.12 and abs(d[1] - mcy) < 0.12:
                cl.append(d)
                placed = True
                break
        if not placed:
            clusters.append([d])
    best = max(clusters, key=len, default=[])
    if len(best) < 3:
        return None
    mcx = sorted(c[0] for c in best)[len(best) // 2]
    mcy = sorted(c[1] for c in best)[len(best) // 2]
    mw = sorted(c[2] for c in best)[len(best) // 2]
    mh = sorted(c[3] for c in best)[len(best) // 2]
    # Facecam bukan wajah di tengah frame utama.
    if 0.4 < mcx < 0.6 and 0.4 < mcy < 0.6:
        return None
    # Tolak wajah STATIS: facecam asli selalu bergerak sedikit
    # (napas, kedip, noise webcam). Avatar/thumbnail di halaman
    # browser yang diam (piksel identik antar frame) bukan facecam.
    # Ditemukan di uji live Tahap 7: deteksi mengira avatar halaman
    # Roblox sebagai facecam sehingga atas klip jadi header channel.
    if _region_is_static(grays, mcx, mcy, mw, mh, width, height):
        return None
    # Perbesar kotak wajah jadi kotak facecam (overlay ~1,7x wajah),
    # paksa rasio 16:9 DALAM PIKSEL (lihat _force_16x9_px), lalu
    # jepit ke dalam frame.
    bw, bh = _force_16x9_px(mw * 1.7, mh * 1.7, width, height)
    if bw * bh > 0.45:  # kotak terlalu besar untuk facecam
        return None
    x = int(max(0, min(width - 1, (mcx - bw / 2) * width)))
    y = int(max(0, min(height - 1, (mcy - bh / 2) * height)))
    w = int(min(bw * width, width - x))
    h = int(min(bh * height, height - y))
    # Jepit ke tepi frame (kotak di sudut) bisa mengubah rasio:
    # paksa kembali 16:9 dengan mengecilkan sisi yang kelebihan.
    # Tanpa ini kotak sudut jadi ~1,75:1 (terukur di segmen c1).
    if w / max(h, 1) > 16 / 9:
        w = int(h * 16 / 9)
    else:
        h = int(w * 9 / 16)
    if w < 80 or h < 45:
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def build_video_filter(facecam_box: dict | None) -> str:
    """Filter FFmpeg untuk kanvas 1080x1920.

    Bila facecam terdeteksi: split — facecam di ATAS (1080x768, 40%)
    dan gameplay di BAWAH (1080x1152, 60%), sesuai spek SupoClip.
    Bila tidak ada: perilaku lama (full-frame scale+crop)."""
    if facecam_box:
        b = facecam_box
        return (
            "[0:v]split=2[cam][game];"
            f"[cam]crop={b['w']}:{b['h']}:{b['x']}:{b['y']},"
            "scale=1080:768:force_original_aspect_ratio=increase,crop=1080:768[top];"
            "[game]scale=1080:1152:force_original_aspect_ratio=increase,crop=1080:1152[bot];"
            "[top][bot]vstack,format=yuv420p"
        )
    return ("scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,format=yuv420p")


def _offset_seek(raw_duration: float, clip_duration: float,
                 start: float) -> tuple[float, float] | None:
    """Hitung (-ss sebelum -i, -ss sesudah -i) untuk encode_clip.

    Bila file mentah sudah seukuran klip (download-sections berhasil
    memotong), kembalikan None — jangan geser, nanti dobel.
    Bila file mentah jauh lebih panjang dari klip (VOD live: selisih
    > 5 detik — download-sections tidak memotong, file = video penuh
    mulai detik 0), geser ke detik start: fast-seek ke keyframe
    sebelum (start-30), lalu accurate-seek sisanya (maks 30 detik
    decode) supaya potongan tepat di detik start.
    BUG A (Tahap 7): tanpa -ss, output berisi detik awal video
    meski kandidatnya di menit ke-16."""
    if raw_duration <= 0 or raw_duration - clip_duration <= 5:
        return None
    input_seek = max(0.0, start - 30.0)
    return (input_seek, start - input_seek)


def encode_clip(raw_file: str, start: float, end: float, output_path: str,
                facecam_box: dict | None = None,
                seek: tuple[float, float] | None = None) -> dict:
    """Encode segmen mentah jadi klip 1080x1920. Kembalikan info hasil:
    {"path", "layout", "facecam_box"}. Dipisah dari download agar
    bisa dites dengan video sintetis tanpa jaringan.

    `seek` (dari _offset_seek, bila sudah dihitung pemanggil) atau
    dihitung di sini dari durasi file mentah: bila file mentah jauh
    lebih panjang dari klip, geser ke detik start sebelum encode."""
    import os
    duration = max(1, int(end) - int(start))
    tmp_path = output_path + ".tmp.mp4"
    layout = "split_top_cam" if facecam_box else "full_frame"
    if seek is None:
        raw_info = probe_video(raw_file)
        seek = _offset_seek(raw_info.get("duration") or 0, duration, start)
    cmd = ["ffmpeg", "-y"]
    if seek is not None:
        cmd += ["-ss", str(round(seek[0], 2))]
    cmd += ["-i", raw_file]
    if seek is not None:
        cmd += ["-ss", str(round(seek[1], 2))]
    cmd += [
        "-t", str(duration),
        "-filter_complex", build_video_filter(facecam_box),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        tmp_path,
    ]
    # Timeout 30 menit: encode 1080x1920 di CPU kecil (VM/server
    # tanpa GPU) untuk klip 30 detik bisa lewat dari 10 menit.
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise RuntimeError(f"FFmpeg gagal: {proc.stderr[-500:]}")
    os.replace(tmp_path, output_path)
    return {"path": output_path, "layout": layout, "facecam_box": facecam_box}


def render_clip_simple(source_url: str, start: float, end: float, output_path: str) -> dict:
    """Render sederhana: unduh segmen via yt-dlp lalu FFmpeg ke 1080x1920.
    Layout split facecam-atas/gameplay-bawah bila facecam terdeteksi,
    bila tidak fallback ke full-frame (dicatat di hasil).
    Kembalikan {"path", "layout", "facecam_box"}."""
    import yt_dlp

    section = f"*{int(start)}-{int(end)}"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "outtmpl": output_path.replace(".mp4", ".raw.%(ext)s"),
        "download_sections": [section],
        "force_keyframes_at_cuts": True,
        "merge_output_format": "mp4",
        "nocheckcertificate": _nocert(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([source_url])
    import glob
    import os
    raw = glob.glob(output_path.replace(".mp4", ".raw.*"))
    if not raw:
        raise RuntimeError("Segmen gagal diunduh")
    raw_file = raw[0]
    try:
        # File mentah dari --download-sections pada VOD live bisa jauh
        # lebih panjang dari segmen yang diminta (Tahap 7: 2208 detik
        # untuk klip 30 detik) karena VOD tidak terpotong — file itu
        # video penuh mulai detik 0, BUKAN segmen mulai detik start
        # (komentar lama yang mengklaim sebaliknya itu salah).
        # Maka: ukur durasi, hitung seek sekali, pakai untuk deteksi
        # facecam (sample dari segmen yang benar) dan encode.
        duration = max(1, int(end) - int(start))
        raw_info = probe_video(raw_file)
        seek = _offset_seek(raw_info.get("duration") or 0, duration, start)
        offset = start if seek is not None else 0.0
        facecam_box = detect_facecam_box(raw_file, duration, offset=offset)
        return encode_clip(raw_file, start, end, output_path, facecam_box, seek=seek)
    finally:
        if os.path.exists(raw_file):
            os.remove(raw_file)
        tmp_path = output_path + ".tmp.mp4"
        if os.path.exists(tmp_path) and not os.path.exists(output_path):
            os.remove(tmp_path)
