#!/usr/bin/env bash
# Launcher backend Auto Clipper di VM Muse (bukan untuk server produksi).
#
# Mengambil API key Gemini dari secure vault (konektor custom.gemini)
# sebagai SURROGATE (hsurr:...) yang fresh tiap start, lalu menjalankan
# uvicorn dengan GEMINI_API_KEY=<surrogate>. Key asli TIDAK PERNAH
# ditulis di file, env yang ter-commit, log, atau chat — sistem (authd)
# menukar surrogate dengan key asli hanya pada request HTTPS ke
# generativelanguage.googleapis.com.
#
# Pemakaian di VM:
#   bash scripts/run-backend.sh
#   # atau: AUTOCLIPPER_PORT=27890 bash scripts/run-backend.sh
#
# Di server produksi JANGAN pakai script ini: pasang GEMINI_API_KEY
# asli lewat .env / EnvironmentFile systemd (lihat DEPLOY.md §3),
# dan biarkan AUTOCLIPPER_YTDLP_NOCERT tidak diset (default 0) supaya
# verifikasi sertifikat tetap jalan.
set -euo pipefail
cd "$(dirname "$0")/.."

SURROGATE="$(python3 -c "
import sys
sys.path.insert(0, '/opt/muse/skills/custom-connector-setup/bin')
from dynamic_credentials import dynamic_credential_entry
print(dynamic_credential_entry('custom.gemini', 'access_token')['surrogate'])
")"
if [ -z "$SURROGATE" ]; then
  echo "Gagal mengambil surrogate Gemini dari vault." >&2
  exit 1
fi

export GEMINI_API_KEY="$SURROGATE"
# Hanya untuk VM sandbox ini (proxy self-signed). Di server: jangan diset.
export AUTOCLIPPER_YTDLP_NOCERT="${AUTOCLIPPER_YTDLP_NOCERT:-1}"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 \
  --port "${AUTOCLIPPER_PORT:-27890}"
