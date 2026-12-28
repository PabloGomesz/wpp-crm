#!/usr/bin/env bash
# Mostra as variáveis prontas para colar no Easypanel, com senhas novas.
# Uso: ./scripts/gerar_env.sh conversas.seudominio.com.br https://crm.seudominio.com.br
set -euo pipefail
[ $# -eq 2 ] || { sed -n '2,3p' "$0"; exit 1; }
conversas=${1#https://}; crm=${2%/}
s() { python3 -c "import secrets; print(secrets.token_hex($1))"; }
cat <<FIM
DEBUG=0
HTTPS=1
SECRET_KEY=$(s 32)
ALLOWED_HOSTS=${conversas%/}
CRM_ORIGENS=$crm
CRM_SEGREDO=$(s 32)
ADMIN_USUARIO=admin
ADMIN_SENHA=$(s 10)
DB_NAME=conversas
DB_USER=conversas
DB_PASSWORD=$(s 24)
OPENWA_API_KEY=$(s 32)
MIDIA_DIAS=365
DOCUMENTOS_DIAS=365
DISCO_AVISO_GB=10
DISCO_CRITICO_GB=2
FIM
