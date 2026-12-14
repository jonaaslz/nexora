"""Servidor FastAPI principal de Nexora.

Orquesta el chat en streaming con Ollama, multimodalidad (imagen/vídeo),
RAG local en SQLite, memoria de 3 capas con retroalimentación contextual,
voz opcional, telemetría, copiloto Sysadmin Debian y calculadora IPv4 ASIR.
"""

from __future__ import annotations

import json
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator

import requests
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database import (  # noqa: E402
    add_feedback_rule,
    add_message,
    create_session,
    delete_feedback_rule,
    delete_rag_document,
    delete_session,
    get_active_rules_for_prompt,
    get_message_turn_context,
    get_profile,
    get_recent_messages,
    get_session,
    init_db,
    list_feedback_rules,
    list_rag_documents,
    list_sessions,
    update_feedback_rule,
    update_profile,
    update_session,
)
from backend.media_handler import cleanup_temp_dir, process_media_upload  # noqa: E402
from backend.network_tools import calculate_ipv4  # noqa: E402
from backend.rag import (  # noqa: E402
    SUPPORTED_DOC_EXTENSIONS,
    get_docs_dir,
    index_file,
    reindex_docs_directory,
    retrieve_relevant_chunks,
)
from backend.sysadmin import (  # noqa: E402
    capture_desktop_screenshot,
    execute_confirmed_command,
    get_telemetry,
    run_quick_diagnostic,
)
from backend.voice import (  # noqa: E402
    get_voice_capabilities,
    synthesize_speech_bytes,
    transcribe_audio_bytes,
)

FRONTEND_DIR = PROJECT_ROOT / "frontend"


def get_ollama_url() -> str:
    return os.environ.get("OLLAMA_URL", "http://localhost:11434").strip().rstrip("/")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    cleanup_temp_dir()
    # Indexar documentos iniciales en ./docs/ si aún no hay documentos registrados
    if not list_rag_documents():
        try:
            reindex_docs_directory(ollama_url=get_ollama_url())
        except Exception:
            pass
    yield
    cleanup_temp_dir()


app = FastAPI(
    title="Nexora AI Assistant",
    description="Asistente personal local estilo J.A.R.V.I.S. para Debian y ASIR",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# ---------------------------------------------------------------------------
# Modelos Pydantic de petición
# ---------------------------------------------------------------------------


class SessionCreateRequest(BaseModel):
    title: str | None = None
    mode: str = "general"
    model: str = ""


class SessionUpdateRequest(BaseModel):
    title: str | None = None
    mode: str | None = None
    model: str | None = None


class AttachmentPayload(BaseModel):
    filename: str
    media_type: str = "image"
    mime_type: str = "image/jpeg"
    width: int = 0
    height: int = 0
    frame_count: int = 1
    duration_sec: float = 0.0
    summary: str = ""
    frames_b64: list[str] = Field(default_factory=list)
    thumbnails: list[str] = Field(default_factory=list)


class ChatStreamRequest(BaseModel):
    session_id: str | None = None
    message: str = ""
    model: str = ""
    mode: str = "general"
    use_rag: bool = True
    live_mode: bool = False
    require_vision: bool = False
    attachments: list[AttachmentPayload] = Field(default_factory=list)


class OllamaPullRequest(BaseModel):
    model: str = "qwen2.5vl:3b"


class ProfileUpdateRequest(BaseModel):
    profile: dict[str, str]


class FeedbackCreateRequest(BaseModel):
    message_id: str
    rating: str = Field(..., pattern="^(helpful|correction)$")
    rule_text: str = ""


class RuleUpdateRequest(BaseModel):
    rule_text: str | None = None
    active: bool | None = None


class DiagnosticRequest(BaseModel):
    kind: str = Field(..., pattern="^(net|services|ports|disk)$")


class ExecuteCommandRequest(BaseModel):
    command: str
    confirmed: bool = False


class NetworkCalcRequest(BaseModel):
    cidr: str
    netmask: str | None = None
    split_prefix: int | None = None
    num_subnets: int | None = None


class TTSRequest(BaseModel):
    text: str


# ---------------------------------------------------------------------------
# UI y Salud
# ---------------------------------------------------------------------------


@app.get("/")
def serve_index() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="No se encontró frontend/index.html")
    return FileResponse(str(index_path))


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": "Nexora",
        "version": "1.0.0",
        "ollama_url": get_ollama_url(),
    }


# ---------------------------------------------------------------------------
# Ollama: Modelos y Streaming
# ---------------------------------------------------------------------------


VISION_MODEL_TAGS = (
    "minicpm-v",
    "llava",
    "vision",
    "moondream",
    "bakllava",
    "qwen2.5vl",
    "qwen2-vl",
    "gemma3",
    "granite3.2-vision",
    "llama3.2-vision",
)


def _is_vision_model(model_name: str) -> bool:
    low = (model_name or "").lower()
    return any(tag in low for tag in VISION_MODEL_TAGS)


def _resolve_vision_model(requested_model: str, ollama_url: str) -> tuple[str, bool, str]:
    """Si el modelo actual no es multimodal, busca uno multimodal instalado en Ollama."""
    if _is_vision_model(requested_model):
        return requested_model, False, ""

    try:
        resp = requests.get(f"{ollama_url}/api/tags", timeout=2.5)
        if resp.status_code == 200:
            raw_models = resp.json().get("models", []) or []
            names = [m.get("name") or m.get("model") or "" for m in raw_models]
            vision_candidates = [n for n in names if n and _is_vision_model(n)]
            if vision_candidates:
                vision_pref = os.environ.get("NEXORA_VISION_MODEL", "minicpm-v").strip().lower()
                vision_candidates.sort(
                    key=lambda n: (0 if vision_pref in n.lower() else 1, n.lower())
                )
                chosen = vision_candidates[0]
                return chosen, True, f"Cambiado automáticamente a {chosen} para analizar la imagen/pantalla."
    except requests.RequestException:
        pass

    return requested_model, False, ""


def _prioritize_models(models: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    default_pref = os.environ.get("NEXORA_DEFAULT_MODEL", "qwen2.5:7b").strip().lower()
    vision_pref = os.environ.get("NEXORA_VISION_MODEL", "minicpm-v").strip().lower()

    def rank(item: dict[str, Any]) -> tuple[int, str]:
        name = str(item.get("name", "")).lower()
        if name == default_pref or name.startswith("qwen2.5:7b"):
            return (0, name)
        if name == vision_pref or name.startswith("minicpm-v"):
            return (1, name)
        if "qwen2.5" in name:
            return (2, name)
        if "llava" in name or "vision" in name:
            return (3, name)
        return (4, name)

    sorted_models = sorted(models, key=rank)
    recommended = sorted_models[0]["name"] if sorted_models else ""
    return sorted_models, recommended


@app.get("/api/ollama/models")
def get_ollama_models() -> dict[str, Any]:
    ollama_url = get_ollama_url()
    try:
        resp = requests.get(f"{ollama_url}/api/tags", timeout=3.0)
        if resp.status_code != 200:
            return {
                "available": False,
                "ollama_url": ollama_url,
                "models": [],
                "recommended": "",
                "error": f"Ollama respondió con código HTTP {resp.status_code}.",
            }
        data = resp.json()
        raw_models = data.get("models", []) or []
        parsed = []
        for m in raw_models:
            name = m.get("name") or m.get("model") or ""
            if not name:
                continue
            size_gb = round((m.get("size", 0) or 0) / (1024**3), 2)
            details = m.get("details") or {}
            is_vision = _is_vision_model(name)
            parsed.append(
                {
                    "name": name,
                    "size_gb": size_gb,
                    "parameter_size": details.get("parameter_size", ""),
                    "quantization": details.get("quantization_level", ""),
                    "is_vision": is_vision,
                }
            )

        ordered, recommended = _prioritize_models(parsed)
        return {
            "available": True,
            "ollama_url": ollama_url,
            "models": ordered,
            "recommended": recommended,
            "error": "" if ordered else "Ollama está activo, pero no tiene modelos descargados (usa `ollama pull qwen2.5:7b`).",
        }
    except requests.ConnectionError:
        return {
            "available": False,
            "ollama_url": ollama_url,
            "models": [],
            "recommended": "",
            "error": (
                f"No se pudo conectar con Ollama en {ollama_url}. "
                "Verifica que el servicio esté ejecutándose (`systemctl status ollama` o `ollama serve`)."
            ),
        }
    except requests.RequestException as exc:
        return {
            "available": False,
            "ollama_url": ollama_url,
            "models": [],
            "recommended": "",
            "error": f"Error al consultar Ollama: {exc}",
        }


@app.post("/api/ollama/pull")
def pull_ollama_model(req: OllamaPullRequest) -> StreamingResponse:
    """Descarga un modelo gratuito en Ollama local (ej. qwen2.5vl:3b o minicpm-v)."""
    target = (req.model or "").strip()
    if not target or not re.match(r"^[A-Za-z0-9._:/-]+$", target):
        raise HTTPException(status_code=400, detail="Nombre de modelo inválido.")

    ollama_url = get_ollama_url()

    async def pull_generator() -> AsyncGenerator[str, None]:
        try:
            with requests.post(
                f"{ollama_url}/api/pull",
                json={"model": target, "stream": True},
                stream=True,
                timeout=(5, 1800),
            ) as resp:
                if resp.status_code != 200:
                    yield _ndjson_line({"error": f"Ollama HTTP {resp.status_code}: {resp.text[:300]}"})
                    return
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if not raw_line:
                        continue
                    yield raw_line + "\n"
        except requests.RequestException as exc:
            yield _ndjson_line({"error": f"No se pudo descargar {target}: {exc}"})

    return StreamingResponse(pull_generator(), media_type="application/x-ndjson")


MODE_INSTRUCTIONS: dict[str, str] = {
    "general": (
        "Modo GENERAL: Asistente personal técnico estilo J.A.R.V.I.S., preciso, "
        "educado, resolutivo y directo. Responde en español salvo términos técnicos."
    ),
    "sysadmin": (
        "Modo SYSADMIN DEBIAN: Especialista en administración de sistemas Debian GNU/Linux "
        "(apt, systemd, journalctl, ip, ss, nftables, netplan, /etc/network/interfaces, permisos, LVM, cron, bash). "
        "Cuando propongas comandos ejecutables para diagnosticar o resolver algo, colócalos en bloques ```bash "
        "claros y explica brevemente qué hace cada comando y sus riesgos antes de ejecutarlo."
    ),
    "redes": (
        "Modo REDES / CISCO IOS: Especialista en redes para ASIR (Cisco IOS, VLANs 802.1Q, trunking, "
        "STP, enrutamiento estático, OSPF, ACLs estándar/extendidas, NAT/PAT, DHCP, DNS y networking en Debian). "
        "Redacta configuraciones completas y auditables, verificando siempre máscaras, wildcards y rangos sin inventar cálculos."
    ),
    "asir": (
        "Modo APUNTES ASIR: Tutor académico de Administración de Sistemas Informáticos en Red. "
        "Explica conceptos con claridad, esquemas estructurados, ejemplos prácticos de examen y cita los apuntes locales cuando estén disponibles."
    ),
}


def _extract_deterministic_cidr_notes(text: str) -> str:
    matches = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b", text or "")
    if not matches:
        return ""
    notes: list[str] = []
    for candidate in dict.fromkeys(matches[:3]):
        try:
            calc = calculate_ipv4(candidate)
            notes.append(
                f"- {calc['network_cidr']}: Red={calc['network_address']}, "
                f"Broadcast={calc['broadcast_address']}, Máscara={calc['netmask']}, "
                f"Wildcard={calc['wildcard_mask']}, Hosts útiles={calc['usable_hosts']} "
                f"({calc['first_host']} - {calc['last_host']})"
            )
        except ValueError:
            continue
    if not notes:
        return ""
    return "CÁLCULOS IPv4 VERIFICADOS (usa estos valores exactos):\n" + "\n".join(notes)


def _build_system_prompt(
    mode: str,
    profile: dict[str, str],
    rules: list[dict[str, Any]],
    rag_chunks: list[dict[str, Any]],
    user_message: str,
    live_mode: bool = False,
) -> str:
    sections: list[str] = [
        (
            "Eres Nexora, una asistente personal de IA local inspirada en J.A.R.V.I.S., "
            "diseñada para apoyar a un estudiante de ASIR en un equipo con Debian."
        ),
        MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["general"]),
        (
            "Reglas de formato: responde en español claro con Markdown limpio (encabezados, listas, tablas y "
            "bloques de código etiquetados como ```bash o ```cisco según corresponda). "
            "No inventes salidas de comandos que no hayas visto ni datos de red."
        ),
    ]

    if live_mode:
        sections.append(
            "MODO CONVERSACIÓN EN VIVO (HUD + VISIÓN DE PANTALLA): "
            "Estás manteniendo una conversación hablada en tiempo real mientras observas la pantalla del usuario. "
            "Responde de forma natural, cercana, concisa y directa (como J.A.R.V.I.S. hablando por voz), "
            "yendo al grano sobre lo que se ve en la captura de pantalla y dando pasos claros y breves. "
            "Evita tablas enormes salvo que sea imprescindible."
        )

    if profile:
        prof_lines = [f"- {k}: {v}" for k, v in profile.items() if str(v).strip()]
        if prof_lines:
            sections.append("ENTORNO Y PERFIL DEL USUARIO (Memoria persistente):\n" + "\n".join(prof_lines))

    if rules:
        rule_lines = []
        for idx, r in enumerate(rules, start=1):
            tag = "CORRECCIÓN" if r["rating"] == "correction" else "PREFERENCIA"
            ctx_hint = ""
            if r.get("user_prompt_context"):
                snippet = r["user_prompt_context"][:100].replace("\n", " ")
                ctx_hint = f" (contexto: '{snippet}')"
            rule_lines.append(f"{idx}. [{tag} | modo {r['mode']}] {r['rule_text']}{ctx_hint}")
        sections.append(
            "REGLAS APRENDIDAS POR RETROALIMENTACIÓN (respétalas estrictamente):\n"
            + "\n".join(rule_lines)
        )

    if rag_chunks:
        rag_lines = []
        for ch in rag_chunks:
            rag_lines.append(
                f"[Fuente: {ch['filename']} | Fragmento #{ch['chunk_index'] + 1}]\n{ch['content']}"
            )
        sections.append(
            "DOCUMENTOS Y APUNTES LOCALES (RAG) — Cita el nombre del archivo cuando uses esta información:\n\n"
            + "\n\n---\n\n".join(rag_lines)
        )

    if mode in ("redes", "asir", "sysadmin"):
        cidr_notes = _extract_deterministic_cidr_notes(user_message)
        if cidr_notes:
            sections.append(cidr_notes)

    return "\n\n".join(sections)


def _ndjson_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


@app.post("/api/chat/stream")
def chat_stream(req: ChatStreamRequest) -> StreamingResponse:
    user_text = (req.message or "").strip()
    if not user_text and not req.attachments:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío.")

    model = (req.model or os.environ.get("NEXORA_DEFAULT_MODEL", "qwen2.5:7b")).strip()
    mode = (req.mode or "general").strip()

    # Crear o validar sesión
    session_id = req.session_id
    session = get_session(session_id) if session_id else None
    if session is None:
        auto_title = (user_text or "Análisis multimedia")[:52]
        if len(user_text) > 52:
            auto_title += "…"
        session = create_session(title=auto_title, mode=mode, model=model)
        session_id = session["id"]
    else:
        # Actualizar título si seguía siendo el genérico y llega el primer mensaje
        if session["title"] == "Nueva conversación" and user_text:
            new_title = user_text[:52] + ("…" if len(user_text) > 52 else "")
            update_session(session_id, title=new_title, mode=mode, model=model)
        else:
            update_session(session_id, mode=mode, model=model)

    # Recopilar frames base64 para Ollama y metadatos para guardar en SQLite
    all_images_b64: list[str] = []
    att_dicts: list[dict[str, Any]] = []
    att_context_lines: list[str] = []
    for att in req.attachments:
        d = att.model_dump()
        att_dicts.append(d)
        frames = d.get("frames_b64") or []
        all_images_b64.extend(frames)
        att_context_lines.append(
            f"- {d['filename']} ({d['media_type']}): {d.get('summary', '')}"
        )

    effective_prompt = user_text or "Analiza los archivos multimedia adjuntos."
    if att_context_lines:
        effective_prompt_for_model = (
            f"{effective_prompt}\n\n[Adjuntos incluidos en este turno:\n"
            + "\n".join(att_context_lines)
            + "]"
        )
    else:
        effective_prompt_for_model = effective_prompt

    # Guardar mensaje de usuario en SQLite
    user_msg = add_message(
        session_id=session_id,
        role="user",
        content=effective_prompt,
        attachments=att_dicts,
    )

    # RAG local
    rag_chunks: list[dict[str, Any]] = []
    rag_method = "disabled"
    if req.use_rag and effective_prompt:
        rag_chunks, rag_method = retrieve_relevant_chunks(
            effective_prompt,
            ollama_url=get_ollama_url(),
        )

    sources_meta = [
        {
            "filename": c["filename"],
            "chunk_index": c["chunk_index"],
            "score": c["score"],
            "method": c["method"],
            "excerpt": c["content"][:220],
        }
        for c in rag_chunks
    ]

    # Memoria de 3 capas: Perfil + Reglas activas + Historial reciente
    profile = get_profile()
    rules = get_active_rules_for_prompt(mode=mode, limit=8)
    history = get_recent_messages(session_id=session_id, limit=13)

    system_prompt = _build_system_prompt(
        mode=mode,
        profile=profile,
        rules=rules,
        rag_chunks=rag_chunks,
        user_message=effective_prompt,
        live_mode=req.live_mode,
    )

    ollama_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    # Incluir mensajes previos de la sesión (excluyendo el último recién insertado para adjuntarle imágenes)
    for msg in history:
        if msg["id"] == user_msg["id"]:
            continue
        ollama_messages.append({"role": msg["role"], "content": msg["content"]})

    effective_model = model
    vision_notice = ""
    text_only_fallback = False
    if all_images_b64:
        effective_model, _switched, vision_notice = _resolve_vision_model(model, get_ollama_url())
        if not _is_vision_model(effective_model) and not req.require_vision and user_text:
            text_only_fallback = True
            vision_notice = (
                "Sin modelo multimodal instalado: respondiendo por texto. "
                "Descarga gratis qwen2.5vl:3b o minicpm-v para que Nexora vea tu pantalla."
            )

    current_user_payload: dict[str, Any] = {
        "role": "user",
        "content": effective_prompt_for_model if not text_only_fallback else effective_prompt,
    }
    if all_images_b64 and not text_only_fallback:
        current_user_payload["images"] = all_images_b64
    ollama_messages.append(current_user_payload)

    async def event_generator() -> AsyncGenerator[str, None]:
        yield _ndjson_line(
            {
                "type": "meta",
                "session_id": session_id,
                "user_message_id": user_msg["id"],
                "sources": sources_meta,
                "rag_method": rag_method,
                "model": effective_model,
                "vision_notice": vision_notice,
                "needs_vision_model": bool(all_images_b64 and not _is_vision_model(effective_model)),
            }
        )

        if all_images_b64 and not _is_vision_model(effective_model) and not text_only_fallback:
            msg_no_vision = (
                f"Tu modelo activo (`{effective_model}`) es solo de texto. "
                "Todos los modelos de Ollama son gratuitos y en tu equipo con **32 GB de RAM** puedes usar sin problema:\n\n"
                "- `qwen2.5vl:3b` (~3.2 GB, rápido en CPU y lee muy bien texto de pantalla)\n"
                "- `minicpm-v` (~5.5 GB, excelente detalle visual)\n\n"
                "```bash\nollama pull qwen2.5vl:3b\n```"
            )
            assistant_msg = add_message(
                session_id=session_id,
                role="assistant",
                content=msg_no_vision,
                sources=sources_meta,
            )
            yield _ndjson_line({"type": "token", "content": msg_no_vision})
            yield _ndjson_line(
                {
                    "type": "done",
                    "session_id": session_id,
                    "assistant_message_id": assistant_msg["id"],
                    "full_content": msg_no_vision,
                    "sources": sources_meta,
                }
            )
            return

        ollama_url = get_ollama_url()
        accumulated: list[str] = []

        try:
            with requests.post(
                f"{ollama_url}/api/chat",
                json={
                    "model": effective_model,
                    "messages": ollama_messages,
                    "stream": True,
                },
                stream=True,
                timeout=(5, 300),
            ) as resp:
                if resp.status_code != 200:
                    err_detail = resp.text[:400]
                    if all_images_b64 and ("vision" in err_detail.lower() or "image" in err_detail.lower()):
                        err_detail += " (Consejo: selecciona un modelo multimodal como minicpm-v o llava para procesar imágenes/vídeos.)"
                    yield _ndjson_line(
                        {
                            "type": "error",
                            "message": f"Ollama devolvió HTTP {resp.status_code}: {err_detail}",
                        }
                    )
                    return

                for raw_line in resp.iter_lines(decode_unicode=True):
                    if not raw_line:
                        continue
                    try:
                        chunk_data = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue

                    if chunk_data.get("error"):
                        yield _ndjson_line(
                            {"type": "error", "message": str(chunk_data["error"])}
                        )
                        return

                    msg_obj = chunk_data.get("message") or {}
                    token = msg_obj.get("content", "")
                    if token:
                        accumulated.append(token)
                        yield _ndjson_line({"type": "token", "content": token})

                    if chunk_data.get("done"):
                        break

        except requests.ConnectionError:
            yield _ndjson_line(
                {
                    "type": "error",
                    "message": (
                        f"No se pudo conectar con Ollama en {ollama_url}. "
                        "Asegúrate de que Ollama está iniciado (`ollama serve`)."
                    ),
                }
            )
            return
        except requests.RequestException as exc:
            yield _ndjson_line({"type": "error", "message": f"Error de conexión con Ollama: {exc}"})
            return

        full_text = "".join(accumulated).strip()
        if not full_text:
            full_text = "No recibí contenido de respuesta del modelo seleccionado."

        assistant_msg = add_message(
            session_id=session_id,
            role="assistant",
            content=full_text,
            sources=sources_meta,
        )

        yield _ndjson_line(
            {
                "type": "done",
                "session_id": session_id,
                "assistant_message_id": assistant_msg["id"],
                "full_content": full_text,
                "sources": sources_meta,
            }
        )

    return StreamingResponse(event_generator(), media_type="application/x-ndjson")


# ---------------------------------------------------------------------------
# Multimedia (Imagen y Vídeo)
# ---------------------------------------------------------------------------


@app.post("/api/media/prepare")
async def prepare_media(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No se recibieron archivos.")
    processed: list[dict[str, Any]] = []
    for upload in files:
        filename = Path(upload.filename or "archivo").name
        content = await upload.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"El archivo '{filename}' está vacío.")
        try:
            item = process_media_upload(filename, content)
            processed.append(item)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"Error procesando '{filename}': {exc}"
            ) from exc
    return {"items": processed}


# ---------------------------------------------------------------------------
# RAG Documentos
# ---------------------------------------------------------------------------


@app.get("/api/docs")
def api_list_docs() -> dict[str, Any]:
    return {
        "docs_dir": str(get_docs_dir()),
        "documents": list_rag_documents(),
    }


@app.post("/api/docs/upload")
async def api_upload_doc(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_name = Path(file.filename or "documento.txt").name
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_DOC_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Formato no permitido ({ext}). Soportados: {', '.join(sorted(SUPPORTED_DOC_EXTENSIONS))}",
        )

    docs_dir = get_docs_dir()
    dest = docs_dir / safe_name
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="El documento subido está vacío.")

    dest.write_bytes(content)
    try:
        doc = index_file(dest, ollama_url=get_ollama_url())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error indexando '{safe_name}': {exc}") from exc

    return {"document": doc}


@app.post("/api/docs/reindex")
def api_reindex_docs() -> dict[str, Any]:
    return reindex_docs_directory(ollama_url=get_ollama_url())


@app.delete("/api/docs/{doc_id}")
def api_delete_doc(doc_id: str, delete_file: bool = Query(default=True)) -> dict[str, Any]:
    doc = delete_rag_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Documento no encontrado.")
    file_deleted = False
    if delete_file:
        p = Path(doc["filepath"])
        try:
            if p.is_file() and p.resolve().is_relative_to(get_docs_dir().resolve()):
                p.unlink()
                file_deleted = True
        except Exception:
            pass
    return {"deleted": True, "id": doc_id, "file_deleted": file_deleted}


# ---------------------------------------------------------------------------
# Sesiones de Chat
# ---------------------------------------------------------------------------


@app.get("/api/sessions")
def api_list_sessions(q: str = Query(default="")) -> dict[str, Any]:
    return {"sessions": list_sessions(query=q)}


@app.post("/api/sessions")
def api_create_session(req: SessionCreateRequest) -> dict[str, Any]:
    session = create_session(
        title=req.title or "Nueva conversación",
        mode=req.mode or "general",
        model=req.model or "",
    )
    return {"session": session}


@app.get("/api/sessions/{session_id}")
def api_get_session(session_id: str) -> dict[str, Any]:
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sesión no encontrada.")
    return {"session": session}


@app.patch("/api/sessions/{session_id}")
def api_update_session(session_id: str, req: SessionUpdateRequest) -> dict[str, Any]:
    updated = update_session(session_id, title=req.title, mode=req.mode, model=req.model)
    if not updated:
        raise HTTPException(status_code=404, detail="Sesión no encontrada.")
    return {"session": updated}


@app.delete("/api/sessions/{session_id}")
def api_delete_session(session_id: str) -> dict[str, Any]:
    if not delete_session(session_id):
        raise HTTPException(status_code=404, detail="Sesión no encontrada.")
    return {"deleted": True, "id": session_id}


# ---------------------------------------------------------------------------
# Memoria de 3 capas (Perfil + Reglas contextuales)
# ---------------------------------------------------------------------------


@app.get("/api/memory/profile")
def api_get_profile() -> dict[str, Any]:
    return {"profile": get_profile()}


@app.put("/api/memory/profile")
def api_update_profile(req: ProfileUpdateRequest) -> dict[str, Any]:
    return {"profile": update_profile(req.profile)}


@app.get("/api/memory/rules")
def api_list_rules() -> dict[str, Any]:
    return {"rules": list_feedback_rules(active_only=False)}


@app.post("/api/memory/feedback")
def api_create_feedback(req: FeedbackCreateRequest) -> dict[str, Any]:
    ctx = get_message_turn_context(req.message_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="Mensaje no encontrado para guardar retroalimentación.")

    rule_text = req.rule_text.strip()
    if req.rating == "correction" and not rule_text:
        raise HTTPException(
            status_code=400,
            detail="Para guardar una corrección debes indicar qué debe corregir o recordar Nexora.",
        )

    if req.rating == "helpful" and not rule_text:
        snippet = ctx["user_prompt_context"][:80].replace("\n", " ")
        rule_text = f"El usuario marcó como útil este enfoque para '{snippet}'."

    rule = add_feedback_rule(
        session_id=ctx["session_id"],
        message_id=ctx["message_id"],
        mode=ctx["mode"],
        rating=req.rating,
        rule_text=rule_text,
        user_prompt_context=ctx["user_prompt_context"],
        attachments_context=ctx["attachments_context"],
        assistant_response_context=ctx["assistant_response_context"],
    )
    return {"rule": rule}


@app.patch("/api/memory/rules/{rule_id}")
def api_update_rule(rule_id: str, req: RuleUpdateRequest) -> dict[str, Any]:
    updated = update_feedback_rule(rule_id, rule_text=req.rule_text, active=req.active)
    if not updated:
        raise HTTPException(status_code=404, detail="Regla no encontrada.")
    return {"rule": updated}


@app.delete("/api/memory/rules/{rule_id}")
def api_delete_rule(rule_id: str) -> dict[str, Any]:
    if not delete_feedback_rule(rule_id):
        raise HTTPException(status_code=404, detail="Regla no encontrada.")
    return {"deleted": True, "id": rule_id}


# ---------------------------------------------------------------------------
# Telemetría, Copiloto Sysadmin y Redes ASIR
# ---------------------------------------------------------------------------


@app.get("/api/telemetry")
def api_telemetry() -> dict[str, Any]:
    return get_telemetry(get_ollama_url())


@app.post("/api/sysadmin/diagnostic")
def api_sysadmin_diagnostic(req: DiagnosticRequest) -> dict[str, Any]:
    timeout = int(os.environ.get("NEXORA_COMMAND_TIMEOUT", "25"))
    try:
        return run_quick_diagnostic(req.kind, timeout=timeout)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/sysadmin/execute")
def api_sysadmin_execute(req: ExecuteCommandRequest) -> dict[str, Any]:
    timeout = int(os.environ.get("NEXORA_COMMAND_TIMEOUT", "25"))
    try:
        return execute_confirmed_command(
            command=req.command,
            confirmed=req.confirmed,
            timeout=timeout,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/sysadmin/screenshot")
def api_sysadmin_screenshot() -> dict[str, Any]:
    try:
        item = capture_desktop_screenshot()
        return {"item": item}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/network/calculate")
def api_network_calculate(req: NetworkCalcRequest) -> dict[str, Any]:
    try:
        return calculate_ipv4(
            cidr=req.cidr,
            netmask=req.netmask,
            split_prefix=req.split_prefix,
            num_subnets=req.num_subnets,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Voz (opcional backend + fallback navegador)
# ---------------------------------------------------------------------------


@app.get("/api/voice/capabilities")
def api_voice_capabilities() -> dict[str, Any]:
    return get_voice_capabilities()


@app.post("/api/voice/stt")
async def api_voice_stt(audio: UploadFile = File(...)) -> dict[str, Any]:
    content = await audio.read()
    if not content:
        raise HTTPException(status_code=400, detail="Archivo de audio vacío.")
    return transcribe_audio_bytes(audio.filename or "audio.webm", content)


@app.post("/api/voice/tts")
def api_voice_tts(req: TTSRequest) -> Response:
    wav_bytes, detail = synthesize_speech_bytes(req.text)
    if wav_bytes is None:
        raise HTTPException(status_code=501, detail=detail)
    return Response(content=wav_bytes, media_type="audio/wav")


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("NEXORA_HOST", "127.0.0.1")
    port = int(os.environ.get("NEXORA_PORT", "8000"))
    uvicorn.run("backend.main:app", host=host, port=port, reload=False)
