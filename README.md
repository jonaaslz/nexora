# Nexora · Asistente Personal de IA Local (estilo J.A.R.V.I.S.)

**Nexora** es una aplicación local autocontenida de asistente de IA con interfaz de chat premium oscuro inspirada en J.A.R.V.I.S., diseñada para ejecutarse en **Debian GNU/Linux con entorno gráfico** sobre un equipo con **AMD Ryzen 7 serie 5000, ~32 GB de RAM y SSD de 500 GB**, conectada a **Ollama** en local (`http://localhost:11434`) y orientada a estudiantes de **ASIR** (Linux, redes y Cisco IOS).

---

## Arquitectura y características principales

- **Backend ligero:** Python 3.11+ con FastAPI + Uvicorn (`127.0.0.1:8000`, sin Node.js ni npm).
- **Conexión inteligente con Ollama:** detección automática de modelos en `/api/tags`, prioridad automática para `qwen2.5:7b` y `minicpm-v`, streaming fluido token a token y avisos claros si Ollama está detenido.
- **Modo Live J.A.R.V.I.S. (Cara/Núcleo Holográfico + Voz + Visión de Pantalla):** interfaz presencial con rostro/núcleo animado reactivo al micrófono, conversación por voz continua (manos libres) y compartición de pantalla en tiempo real (`getDisplayMedia` o captura de escritorio Debian) para que Nexora vea tu terminal, Packet Tracer o editor y te ayude mientras conversas.
- **Chat multimodal optimizado para CPU (sin GPU dedicada):**
  - Imágenes (`.png`, `.jpg`, `.jpeg`, `.webp`) redimensionadas a máximo `1024px` con Pillow.
  - Vídeos (`.mp4`, `.mkv`, `.webm`, `.avi`) procesados con OpenCV extrayendo **1 fotograma cada 4 segundos** (máximo **6 fotogramas**, ancho máximo **768px**) con **borrado automático inmediato de archivos temporales** en `./data/tmp`.
- **RAG local en SQLite (`./data/nexora.db`):**
  - Lectura de `.pdf` (`pypdf`) y `.txt`, `.md`, `.log`, `.cfg`, `.conf`, `.json`, `.csv`.
  - Embeddings con Ollama (`/api/embeddings`, modelo `nomic-embed-text`) y similitud coseno en NumPy, con **fallback automático a búsqueda léxica** si no hay modelo de embeddings disponible.
- **Memoria persistente en 3 capas:**
  1. **Perfil y entorno:** formulario editable en SQLite (distro Debian, interfaz de red, puerto consola Cisco `/dev/ttyUSB0`, preferencias).
  2. **Retroalimentación consciente del contexto:** botones `Útil` y `Corregir` en cada respuesta. Al corregir, se almacena la regla **junto con la pregunta previa, adjuntos y respuesta original del turno**.
  3. **Historial de conversaciones:** creación, búsqueda, continuación y borrado.
- **Voz (entrada y salida):** Web Speech API en navegador de serie, más soporte opcional en backend con `faster-whisper` (STT) y `piper-tts` (TTS).
- **Copiloto Sysadmin Debian:** comandos en bloques con botón **"Ejecutar en Debian"** bajo confirmación explícita obligatoria, diagnósticos en 1 clic (*Estado Red*, *Servicios fallidos*, *Puertos abiertos*, *Uso de disco*) y análisis de salidas con Nexora.
- **Redes y Cisco IOS (ASIR):** calculadora IPv4 / subredes determinista en Python (`ipaddress`) sin alucinaciones aritméticas.
- **Telemetría en tiempo real:** panel lateral con CPU, RAM, disco, IP local, uptime y estado de Ollama.

---

## Estructura del proyecto

```text
nexora/
├── backend/
│   ├── main.py              # FastAPI, streaming Ollama, voz, sysadmin, RAG, memoria y redes
│   ├── database.py          # SQLite: sesiones, mensajes, adjuntos, perfil, reglas con contexto y RAG
│   ├── rag.py               # PDF/texto, chunking, embeddings Ollama + fallback léxico
│   ├── media_handler.py     # Imágenes (Pillow) y frames de vídeo (OpenCV) + limpieza temporal
│   ├── voice.py             # Integración opcional faster-whisper / piper-tts
│   ├── sysadmin.py          # Telemetría psutil, diagnósticos rápidos y ejecución confirmada
│   └── network_tools.py     # Calculadora IPv4/subredes determinista con ipaddress
├── frontend/
│   ├── index.html           # UI de chat premium estilo J.A.R.V.I.S.
│   ├── styles.css           # Tema oscuro técnico, tipografía clara y responsive
│   └── app.js               # Streaming, adjuntos, voz, feedback contextual y consola
├── docs/
│   └── guia_rapida_asir.md  # Apuntes iniciales para probar RAG al arrancar
├── .env.example
├── requirements.txt
├── install_debian.sh
├── start_nexora.sh
└── README.md
```

---

## 1. Transferir el proyecto a Debian

### Opción A: Mediante `scp` / `rsync` por red local
Desde el equipo origen hacia tu máquina Debian:
```bash
scp -r nexora usuario@IP_DEBIAN:~/
```

### Opción B: Mediante pendrive / archivo comprimido
1. Comprime la carpeta `nexora` (sin `.venv` ni `data/` si existieran).
2. En Debian, descomprime en tu carpeta personal, por ejemplo `~/nexora`:
   ```bash
   cd ~/nexora
   ```
3. *(Opcional si copiaste desde Windows)* Asegúrate de que los scripts `.sh` tengan saltos de línea Unix:
   ```bash
   sed -i 's/\r$//' install_debian.sh start_nexora.sh
   chmod +x install_debian.sh start_nexora.sh
   ```

---

## 2. Requisitos previos en Debian (12 / 13)

Instala Python 3.11+, `venv`, `pip` y librerías base necesarias para OpenCV/Pillow en entorno gráfico:
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip libgl1 libglib2.0-0
```

Instala y habilita **Ollama** (si aún no lo tienes):
```bash
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl enable --now ollama
```

Descarga los modelos recomendados para **Ryzen 7 + 32 GB RAM** (sin GPU dedicada):
```bash
# Modelo principal rápido y muy capaz para Linux/Cisco/ASIR
ollama pull qwen2.5:7b

# Modelo multimodal para analizar capturas de pantalla y fotogramas de vídeo
ollama pull minicpm-v

# Modelo ligero para embeddings RAG en local
ollama pull nomic-embed-text
```

---

## 3. Instalación y arranque en Debian

Ejecuta el instalador una sola vez:
```bash
cd ~/nexora
./install_debian.sh
```

Arranca Nexora cuando quieras usarla:
```bash
./start_nexora.sh
```
Esto cargará `.env`, activará `.venv`, iniciará Uvicorn en `http://127.0.0.1:8000` y abrirá automáticamente tu navegador en Debian.

---

## 4. Configuración opcional de voz offline (`faster-whisper` + `piper-tts`)

De serie, Nexora utiliza la **Web Speech API** del navegador (funciona inmediatamente en Chromium/Chrome/Edge sin instalar nada adicional).

Si deseas **reconocimiento y síntesis de voz 100% offline en el backend Debian**:

1. Activa el entorno virtual e instala `faster-whisper`:
   ```bash
   cd ~/nexora
   source .venv/bin/activate
   pip install faster-whisper
   ```
2. Para TTS offline con `piper-tts`:
   ```bash
   pip install piper-tts
   ```
   Descarga un modelo de voz en español `.onnx` y su `.onnx.json` (por ejemplo `es_ES-davefx-medium.onnx` desde el repositorio oficial de Piper/HuggingFace), colócalo en `~/nexora/data/voices/` y configura en `.env`:
   ```env
   NEXORA_WHISPER_MODEL=base
   NEXORA_PIPER_MODEL=./data/voices/es_ES-davefx-medium.onnx
   ```
3. Reinicia `./start_nexora.sh`. Nexora detectará automáticamente ambos motores y mostrará `Voz: Whisper/Piper` en la barra superior. Si alguno no está presente, degradará sin errores a `WebSpeech`.

---

## 5. Uso rápido de las funciones clave

- **Modo Live (Cara + Voz + Pantalla):** pulsa **Modo Live** en la barra superior, haz clic en **Compartir pantalla** (o captura tu escritorio Debian) y pulsa **Hablar con Nexora**. Puedes activar **Conversación continua** para hablar sin tocar el ratón mientras Nexora mira tu pantalla y cambia automáticamente a `minicpm-v` / `llava` si está instalado.
- **RAG con tus apuntes:** coloca archivos `.pdf`, `.md`, `.txt`, `.cfg`, `.conf` o `.log` en `./docs/` (o súbelos desde la pestaña **Documentos (RAG)**) y pulsa **Reindexar carpeta ./docs/**.
- **Análisis de vídeos sin llenar el SSD:** arrastra un `.mp4`/`.mkv`/`.webm` a la barra del chat; Nexora extrae como máximo 6 fotogramas clave a 768px, borra el temporal al instante y los envía al modelo multimodal (`minicpm-v`).
- **Memoria con correcciones reales:** si una respuesta no te convence, pulsa **Corregir**, escribe la regla y Nexora guardará el contexto completo del turno en SQLite para futuras respuestas.
- **Ejecución segura en Debian:** en bloques de comandos `bash` o en la pestaña **Consola Debian**, pulsa **Ejecutar en Debian** y confirma explícitamente en el modal antes de ejecutar nada en el sistema.
