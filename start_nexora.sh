#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Copiar .env si no existe
if [ ! -f "$SCRIPT_DIR/.env" ] && [ -f "$SCRIPT_DIR/.env.example" ]; then
  cp "$SCRIPT_DIR/.env.example" "$SCRIPT_DIR/.env"
  echo "[Nexora] Archivo .env creado desde .env.example"
fi

# Cargar variables de .env de forma segura para conocer HOST/PORT
if [ -f "$SCRIPT_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$SCRIPT_DIR/.env"
  set +a
fi

HOST="${NEXORA_HOST:-127.0.0.1}"
PORT="${NEXORA_PORT:-8000}"

if [ ! -d "$SCRIPT_DIR/.venv" ]; then
  echo "[ERROR] No existe el entorno virtual .venv."
  echo "Ejecuta primero: ./install_debian.sh"
  exit 1
fi

mkdir -p "$SCRIPT_DIR/data" "$SCRIPT_DIR/data/tmp" "$SCRIPT_DIR/docs"

# Activar entorno virtual
# shellcheck disable=SC1091
source "$SCRIPT_DIR/.venv/bin/activate"

URL="http://${HOST}:${PORT}"
echo "[Nexora] Iniciando servidor en ${URL} ..."

# Abrir navegador en Debian con interfaz gráfica cuando el puerto esté escuchando
if command -v xdg-open >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  (
    for _ in $(seq 1 30); do
      if python -c "import urllib.request; urllib.request.urlopen('${URL}/api/health', timeout=1)" >/dev/null 2>&1; then
        xdg-open "$URL" >/dev/null 2>&1 &
        break
      fi
      sleep 0.5
    done
  ) &
fi

exec python -m uvicorn backend.main:app --host "$HOST" --port "$PORT"
