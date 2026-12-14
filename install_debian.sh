#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "=============================================="
echo "  Instalador de Nexora para Debian GNU/Linux  "
echo "=============================================="

# Verificar Python 3.11+
if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 no está instalado."
  echo "Ejecuta: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi

PY_VER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
PY_OK=$(python3 -c 'import sys; print(int(sys.version_info >= (3, 11)))')
if [ "$PY_OK" != "1" ]; then
  echo "[AVISO] Se detectó Python $PY_VER. Se recomienda Python 3.11 o superior."
fi

# Comprobar soporte de venv en Debian
if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "[ERROR] Falta el módulo python3-venv."
  echo "Ejecuta: sudo apt update && sudo apt install -y python3-venv"
  exit 1
fi

# Crear estructura de directorios persistentes
mkdir -p "$SCRIPT_DIR/data" "$SCRIPT_DIR/data/tmp" "$SCRIPT_DIR/docs"

# Copiar .env si no existe
if [ ! -f "$SCRIPT_DIR/.env" ] && [ -f "$SCRIPT_DIR/.env.example" ]; then
  cp "$SCRIPT_DIR/.env.example" "$SCRIPT_DIR/.env"
  echo "[OK] Creado .env a partir de .env.example"
fi

# Crear entorno virtual aislado
if [ ! -d "$SCRIPT_DIR/.venv" ]; then
  echo "[1/3] Creando entorno virtual .venv..."
  python3 -m venv "$SCRIPT_DIR/.venv"
else
  echo "[1/3] Entorno virtual .venv ya existe."
fi

# Activar e instalar dependencias
# shellcheck disable=SC1091
source "$SCRIPT_DIR/.venv/bin/activate"

echo "[2/3] Actualizando pip e instalando dependencias de requirements.txt..."
python -m pip install --upgrade pip
pip install -r "$SCRIPT_DIR/requirements.txt"

echo "[3/3] Aplicando permisos de ejecución a scripts..."
chmod +x "$SCRIPT_DIR/install_debian.sh" "$SCRIPT_DIR/start_nexora.sh"

echo ""
echo "----------------------------------------------"
echo "  Instalación completada correctamente."
echo "----------------------------------------------"
if command -v ollama >/dev/null 2>&1; then
  echo "[OK] Ollama detectado en el sistema."
  echo "Modelos recomendados para Ryzen 7 + 32 GB RAM:"
  echo "  ollama pull qwen2.5:7b"
  echo "  ollama pull minicpm-v"
  echo "  ollama pull nomic-embed-text"
else
  echo "[AVISO] Ollama no está en PATH."
  echo "Instálalo en Debian con: curl -fsSL https://ollama.com/install.sh | sh"
fi
echo ""
echo "Para iniciar Nexora ejecuta: ./start_nexora.sh"
