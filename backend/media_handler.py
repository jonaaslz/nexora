"""Procesamiento multimodal ligero (imágenes y vídeo) optimizado para CPU Ryzen.

- Imágenes (.png, .jpg, .jpeg, .webp): redimensionado máximo a 1024px y base64.
- Vídeos (.mp4, .mkv, .webm, .avi): extracción con OpenCV (1 frame cada 4s,
  máximo 6 fotogramas, ancho máximo 768px) y borrado automático del archivo
  temporal para proteger el SSD de 500 GB.
"""

from __future__ import annotations

import base64
import io
import os
import uuid
from pathlib import Path
from typing import Any

import cv2
from PIL import Image, ImageOps

from backend.database import resolve_project_path

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".avi"}


def get_temp_dir() -> Path:
    temp_dir = resolve_project_path("NEXORA_TEMP_DIR", "./data/tmp")
    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir


def cleanup_temp_dir() -> int:
    """Elimina cualquier archivo temporal huérfano en data/tmp."""
    temp_dir = get_temp_dir()
    removed = 0
    for entry in temp_dir.iterdir():
        if entry.is_file():
            try:
                entry.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _encode_pil_to_b64(img: Image.Image, quality: int = 85) -> tuple[str, int, int]:
    rgb = img.convert("RGB") if img.mode not in ("RGB", "L") else img
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    raw_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return raw_b64, rgb.width, rgb.height


def process_image_bytes(filename: str, content: bytes) -> dict[str, Any]:
    """Redimensiona una imagen a máximo NEXORA_IMAGE_MAX_PX y devuelve base64 + miniatura."""
    max_px = int(os.environ.get("NEXORA_IMAGE_MAX_PX", "1024"))
    with Image.open(io.BytesIO(content)) as img:
        img = ImageOps.exif_transpose(img)
        if max(img.width, img.height) > max_px:
            img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
        raw_b64, width, height = _encode_pil_to_b64(img, quality=86)

        thumb_img = img.copy()
        thumb_img.thumbnail((320, 320), Image.Resampling.LANCZOS)
        thumb_b64, _, _ = _encode_pil_to_b64(thumb_img, quality=76)

    return {
        "attachment_id": str(uuid.uuid4()),
        "filename": filename,
        "media_type": "image",
        "mime_type": "image/jpeg",
        "width": width,
        "height": height,
        "frame_count": 1,
        "duration_sec": 0.0,
        "summary": f"Imagen {width}×{height}px",
        "frames_b64": [raw_b64],
        "thumbnails": [f"data:image/jpeg;base64,{thumb_b64}"],
    }


def process_video_bytes(filename: str, content: bytes) -> dict[str, Any]:
    """Extrae fotogramas clave con OpenCV y borra el archivo temporal inmediatamente."""
    interval_sec = float(os.environ.get("NEXORA_VIDEO_INTERVAL_SEC", "4"))
    max_frames = int(os.environ.get("NEXORA_VIDEO_MAX_FRAMES", "6"))
    target_width = int(os.environ.get("NEXORA_VIDEO_FRAME_WIDTH", "768"))

    suffix = Path(filename).suffix.lower() or ".mp4"
    temp_path = get_temp_dir() / f"nexora_vid_{uuid.uuid4().hex}{suffix}"

    frames_b64: list[str] = []
    thumbnails: list[str] = []
    out_width = 0
    out_height = 0
    duration_sec = 0.0

    try:
        temp_path.write_bytes(content)
        cap = cv2.VideoCapture(str(temp_path))
        if not cap.isOpened():
            raise ValueError(f"No se pudo abrir el vídeo '{filename}' con OpenCV.")

        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if fps > 0 and total_frames > 0:
                duration_sec = total_frames / fps

            # Calculamos índices representativos: 1 cada interval_sec, máximo max_frames
            if fps > 0 and total_frames > 0:
                step = max(1, int(round(fps * interval_sec)))
                indices = list(range(0, total_frames, step))[:max_frames]
                if not indices:
                    indices = [0]
            else:
                indices = [0]

            for frame_idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    continue

                h, w = frame_bgr.shape[:2]
                if w > target_width and target_width > 0:
                    scale = target_width / float(w)
                    new_w = target_width
                    new_h = max(1, int(round(h * scale)))
                    frame_bgr = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)

                out_height, out_width = frame_bgr.shape[:2]
                ok_enc, buf = cv2.imencode(
                    ".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82]
                )
                if not ok_enc:
                    continue

                raw_b64 = base64.b64encode(buf.tobytes()).decode("ascii")
                frames_b64.append(raw_b64)

                # Miniatura ligera para la UI
                thumb_w = 260
                if out_width > thumb_w:
                    t_scale = thumb_w / float(out_width)
                    thumb_bgr = cv2.resize(
                        frame_bgr,
                        (thumb_w, max(1, int(round(out_height * t_scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                    ok_t, t_buf = cv2.imencode(
                        ".jpg", thumb_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 72]
                    )
                    t_b64 = base64.b64encode(t_buf.tobytes()).decode("ascii") if ok_t else raw_b64
                else:
                    t_b64 = raw_b64
                thumbnails.append(f"data:image/jpeg;base64,{t_b64}")
        finally:
            cap.release()
    finally:
        # Limpieza obligatoria inmediata del archivo temporal
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass

    if not frames_b64:
        raise ValueError(f"No se pudieron extraer fotogramas válidos de '{filename}'.")

    dur_label = f"{duration_sec:.1f}s" if duration_sec > 0 else "duración desconocida"
    return {
        "attachment_id": str(uuid.uuid4()),
        "filename": filename,
        "media_type": "video",
        "mime_type": "image/jpeg",
        "width": out_width,
        "height": out_height,
        "frame_count": len(frames_b64),
        "duration_sec": round(duration_sec, 1),
        "summary": f"Vídeo {dur_label} · {len(frames_b64)} fotograma(s) clave ({out_width}px)",
        "frames_b64": frames_b64,
        "thumbnails": thumbnails,
    }


def process_media_upload(filename: str, content: bytes) -> dict[str, Any]:
    """Despacha imagen o vídeo según su extensión."""
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return process_image_bytes(filename, content)
    if ext in VIDEO_EXTENSIONS:
        return process_video_bytes(filename, content)
    supported = ", ".join(sorted(IMAGE_EXTENSIONS | VIDEO_EXTENSIONS))
    raise ValueError(f"Formato multimedia no soportado ({ext}). Permitidos: {supported}")
