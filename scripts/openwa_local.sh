#!/usr/bin/env bash
# Roda o OpenWA na sua máquina, sem Docker (precisa de Node 22.19+ e git).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSAO=v0.42.0
CHAVE=$(sed -n 's/^OPENWA_API_KEY=//p' .env)
[ ${#CHAVE} -ge 32 ] || { echo "Defina OPENWA_API_KEY (32+ caracteres) no .env"; exit 1; }

if [ ! -f .openwa/dist/main.js ]; then
  [ -d .openwa ] || git clone --depth 1 --branch "$VERSAO" https://github.com/rmyndharis/OpenWA.git .openwa
  (cd .openwa && PUPPETEER_SKIP_DOWNLOAD=true npm ci --no-audit --no-fund && npm run build)
fi

cd .openwa
export NODE_ENV=development ENGINE_TYPE=baileys PORT=2785 BIND_HOST=127.0.0.1
export API_MASTER_KEY="$CHAVE" AUTO_START_SESSIONS=true RESOLVE_LID_TO_PHONE=true
export SSRF_ALLOWED_HOSTS=localhost,127.0.0.1
export WEBHOOK_MEDIA_INLINE_MAX_BYTES=0 WEBHOOK_FAILURE_PAYLOAD_RETENTION_HOURS=72
export MESSAGE_RETENTION_DAYS=30 # o Django guarda a cópia definitiva
# O limite padrão (1.000 por hora) é para uso público; aqui só o Django chama o OpenWA.
export RATE_LIMIT_SHORT_LIMIT=50 RATE_LIMIT_MEDIUM_LIMIT=1000 RATE_LIMIT_LONG_LIMIT=20000
exec node dist/main
