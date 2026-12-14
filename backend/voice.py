"""Soporte opcional en backend para voz offline (faster-whisper y piper-tts).

Si estas dependencias no están instaladas en el entorno virtual, el módulo
reporta disponibilidad=False y el frontend utiliza Web Speech API sin errores.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from backend.media_handler import get_temp_dir

_WHISPER_INSTANCE: Any = None


def _is_faster_whisper_installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _is_piper_installed() -> bool:
    return (
        importlib.util.find_spec("piper") is not None
        or shutil.which("piper") is not None
        or shutil.which("piper-tts") is not None
    )


def _get_piper_model_path() -> Path | None:
    raw = os.environ.get("NEXORA_PIPER_MODEL", "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_file() else None


def get_voice_capabilities() -> dict[str, Any]:
    """Informa de las capacidades STT/TTS disponibles en backend y navegador."""
    fw_ok = _is_faster_whisper_installed()
    piper_ok = _is_piper_installed()
    piper_model = _get_piper_model_path()

    return {
        "faster_whisper_installed": fw_ok,
        "piper_installed": piper_ok,
        "piper_model_configured": piper_model is not None,
        "stt_backend": "faster-whisper" if fw_ok else "browser-web-speech",
        "tts_backend": "piper-tts" if (piper_ok and piper_model is not None) else "browser-web-speech",
    }


def transcribe_audio_bytes(filename: str, content: bytes) -> dict[str, Any]:
    """Transcribe audio mediante faster-whisper si está disponible."""
    if not _is_faster_whisper_installed():
        return {
            "available": False,
            "text": "",
            "detail": "faster-whisper no está instalado. Usando dictado Web Speech API del navegador.",
        }

    global _WHISPER_INSTANCE
    from faster_whisper import WhisperModel  # type: ignore

    model_name = os.environ.get("NEXORA_WHISPER_MODEL", "base").strip() or "base"
    if _WHISPER_INSTANCE is None:
        _WHISPER_INSTANCE = WhisperModel(model_name, device="cpu", compute_type="int8")

    suffix = Path(filename or "audio.webm").suffix or ".webm"
    temp_audio = get_temp_dir() / f"nexora_stt_{uuid.uuid4().hex}{suffix}"
    try:
        temp_audio.write_bytes(content)
        segments, info = _WHISPER_INSTANCE.transcribe(
            str(temp_audio),
            language="es",
            vad_filter=True,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        return {
            "available": True,
            "text": text,
            "language": getattr(info, "language", "es"),
            "backend": "faster-whisper",
        }
    finally:
        try:
            if temp_audio.exists():
                temp_audio.unlink()
        except OSError:
            pass


def synthesize_speech_bytes(text: str) -> tuple[bytes | None, str]:
    """Sintetiza voz WAV con piper-tts si está instalado y hay modelo .onnx configurado."""
    clean_text = (text or "").strip()
    if not clean_text:
        return None, "Texto vacío."

    model_path = _get_piper_model_path()
    piper_bin = shutil.which("piper") or shutil.which("piper-tts")
    if not _is_piper_installed() or model_path is None:
        return (
            None,
            "piper-tts o NEXORA_PIPER_MODEL no configurados. Usando speechSynthesis del navegador.",
        )

    temp_wav = get_temp_dir() / f"nexora_tts_{uuid.uuid4().hex}.wav"
    try:
        if piper_bin:
            proc = subprocess.run(
                [piper_bin, "--model", str(model_path), "--output_file", str(temp_wav)],
                input=clean_text,
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=30,
            )
            if proc.returncode != 0 or not temp_wav.is_file():
                return None, f"Error ejecutando piper: {proc.stderr.strip()}"
            return temp_wav.read_bytes(), ""

        # Fallback a módulo Python piper.voice si solo se instaló como paquete
        import wave
        from piper.voice import PiperVoice  # type: ignore

        voice = PiperVoice.load(str(model_path))
        with wave.open(str(temp_wav), "wb") as wav_file:
            voice.synthesize(clean_text, wav_file)
        return temp_wav.read_bytes(), ""
    except Exception as exc:
        return None, f"Error en síntesis Piper: {exc}"
    finally:
        try:
            if temp_wav.exists():
                temp_wav.unlink()
        except OSError:
            pass
