"""Capa de persistencia SQLite para Nexora.

Gestiona sesiones de chat, mensajes, adjuntos multimedia, perfil del entorno
Debian/ASIR, reglas de retroalimentación con contexto explícito e índice RAG.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env_file() -> None:
    """Carga variables desde .env en la raíz del proyecto sin sobrescribir las existentes."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)
    except OSError:
        pass


load_env_file()


def resolve_project_path(env_key: str, default_rel: str) -> Path:
    """Resuelve una ruta configurable relativa a PROJECT_ROOT o absoluta."""
    raw = os.environ.get(env_key, default_rel).strip() or default_rel
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (PROJECT_ROOT / path).resolve()
    return path


def utc_now_iso() -> str:
    """Devuelve la marca temporal UTC en formato ISO-8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db_path() -> Path:
    """Obtiene la ruta del fichero SQLite y asegura que exista su carpeta padre."""
    db_path = resolve_project_path("NEXORA_DB_PATH", "./data/nexora.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


@contextmanager
def get_conn() -> Generator[sqlite3.Connection, None, None]:
    """Context manager para conexiones SQLite seguras con WAL y claves foráneas."""
    conn = sqlite3.connect(str(get_db_path()), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


DEFAULT_PROFILE: dict[str, str] = {
    "user_name": "Estudiante ASIR",
    "os_distro": "Debian 13 (Trixie) con interfaz gráfica",
    "hardware": "AMD Ryzen 7 serie 5000 · 32 GB RAM · SSD 500 GB",
    "network_interface": "enp3s0 / eth0",
    "cisco_serial_port": "/dev/ttyUSB0 (9600 8N1)",
    "preferred_shell": "bash",
    "preferences": (
        "Respuestas claras estilo J.A.R.V.I.S., comandos verificables para Debian, "
        "buenas prácticas de redes Cisco y explicaciones paso a paso orientadas a ASIR."
    ),
    "custom_notes": "",
}


def init_db() -> None:
    """Crea el esquema completo de SQLite y siembra valores iniciales de perfil."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'general',
                model TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources_json TEXT NOT NULL DEFAULT '[]',
                attachments_json TEXT NOT NULL DEFAULT '[]',
                feedback_status TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session_created
                ON messages(session_id, created_at);

            CREATE TABLE IF NOT EXISTS attachments (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                filename TEXT NOT NULL,
                media_type TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                frame_count INTEGER NOT NULL DEFAULT 1,
                duration_sec REAL NOT NULL DEFAULT 0.0,
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS profile_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feedback_rules (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL DEFAULT '',
                message_id TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'general',
                rating TEXT NOT NULL,
                rule_text TEXT NOT NULL,
                user_prompt_context TEXT NOT NULL DEFAULT '',
                attachments_context TEXT NOT NULL DEFAULT '',
                assistant_response_context TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rag_documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                filepath TEXT NOT NULL UNIQUE,
                file_type TEXT NOT NULL,
                file_size INTEGER NOT NULL DEFAULT 0,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                embedding_model TEXT NOT NULL DEFAULT '',
                indexed_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rag_chunks (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL REFERENCES rag_documents(id) ON DELETE CASCADE,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                embedding_json TEXT NOT NULL DEFAULT '',
                keywords TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc
                ON rag_chunks(document_id, chunk_index);
            """
        )

        now = utc_now_iso()
        for key, value in DEFAULT_PROFILE.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO profile_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, value, now),
            )


# ---------------------------------------------------------------------------
# Sesiones y mensajes
# ---------------------------------------------------------------------------


def create_session(
    title: str = "Nueva conversación",
    mode: str = "general",
    model: str = "",
) -> dict[str, Any]:
    """Crea una nueva sesión de chat."""
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    clean_title = (title or "Nueva conversación").strip()[:120]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, title, mode, model, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, clean_title, mode or "general", model or "", now, now),
        )
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row) if row else {}


def list_sessions(query: str = "") -> list[dict[str, Any]]:
    """Lista sesiones ordenadas por actualización reciente, filtrando por texto si aplica."""
    q = query.strip()
    with get_conn() as conn:
        if q:
            like = f"%{q}%"
            rows = conn.execute(
                """
                SELECT DISTINCT s.*,
                    (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                LEFT JOIN messages m2 ON m2.session_id = s.id
                WHERE s.title LIKE ? OR m2.content LIKE ?
                ORDER BY s.updated_at DESC
                """,
                (like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT s.*,
                    (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                ORDER BY s.updated_at DESC
                """
            ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str) -> dict[str, Any] | None:
    """Devuelve una sesión con sus mensajes deserializados."""
    with get_conn() as conn:
        s_row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not s_row:
            return None
        m_rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE session_id = ?
            ORDER BY created_at ASC, rowid ASC
            """,
            (session_id,),
        ).fetchall()

    messages: list[dict[str, Any]] = []
    for row in m_rows:
        item = dict(row)
        item["sources"] = _safe_json_loads(item.pop("sources_json", "[]"), [])
        item["attachments"] = _safe_json_loads(item.pop("attachments_json", "[]"), [])
        messages.append(item)

    session = dict(s_row)
    session["messages"] = messages
    return session


def update_session(
    session_id: str,
    title: str | None = None,
    mode: str | None = None,
    model: str | None = None,
) -> dict[str, Any] | None:
    """Actualiza metadatos de una sesión."""
    updates: list[str] = []
    params: list[Any] = []
    if title is not None:
        updates.append("title = ?")
        params.append(title.strip()[:120] or "Conversación sin título")
    if mode is not None:
        updates.append("mode = ?")
        params.append(mode.strip() or "general")
    if model is not None:
        updates.append("model = ?")
        params.append(model.strip())

    if not updates:
        return get_session(session_id)

    updates.append("updated_at = ?")
    params.append(utc_now_iso())
    params.append(session_id)

    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE sessions SET {', '.join(updates)} WHERE id = ?",
            params,
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row) if row else None


def delete_session(session_id: str) -> bool:
    """Elimina una sesión y sus mensajes/adjuntos en cascada."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cur.rowcount > 0


def add_message(
    session_id: str,
    role: str,
    content: str,
    sources: list[dict[str, Any]] | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inserta un mensaje en la sesión y actualiza su timestamp."""
    msg_id = str(uuid.uuid4())
    now = utc_now_iso()
    sources_list = sources or []
    att_list = attachments or []

    # Guardamos solo metadatos y miniaturas ligeras para no inflar la base SQLite
    compact_attachments = []
    for att in att_list:
        compact_attachments.append(
            {
                "filename": att.get("filename", "archivo"),
                "media_type": att.get("media_type", "image"),
                "mime_type": att.get("mime_type", "image/jpeg"),
                "width": att.get("width", 0),
                "height": att.get("height", 0),
                "frame_count": att.get("frame_count", 1),
                "duration_sec": att.get("duration_sec", 0.0),
                "summary": att.get("summary", ""),
                "thumbnails": (att.get("thumbnails") or [])[:6],
            }
        )

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO messages (
                id, session_id, role, content, sources_json, attachments_json, feedback_status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, '', ?)
            """,
            (
                msg_id,
                session_id,
                role,
                content,
                json.dumps(sources_list, ensure_ascii=False),
                json.dumps(compact_attachments, ensure_ascii=False),
                now,
            ),
        )

        for att in compact_attachments:
            conn.execute(
                """
                INSERT INTO attachments (
                    id, session_id, message_id, filename, media_type, mime_type,
                    width, height, frame_count, duration_sec, summary, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    session_id,
                    msg_id,
                    att["filename"],
                    att["media_type"],
                    att["mime_type"],
                    int(att["width"]),
                    int(att["height"]),
                    int(att["frame_count"]),
                    float(att["duration_sec"]),
                    att["summary"],
                    now,
                ),
            )

        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()

    item = dict(row) if row else {}
    item["sources"] = sources_list
    item["attachments"] = compact_attachments
    item.pop("sources_json", None)
    item.pop("attachments_json", None)
    return item


def get_recent_messages(session_id: str, limit: int = 12) -> list[dict[str, Any]]:
    """Obtiene los últimos mensajes de una sesión en orden cronológico."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM (
                SELECT *, rowid AS _rid FROM messages
                WHERE session_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
            ) sub
            ORDER BY created_at ASC, _rid ASC
            """,
            (session_id, limit),
        ).fetchall()

    result = []
    for row in rows:
        item = dict(row)
        item.pop("_rid", None)
        item["sources"] = _safe_json_loads(item.pop("sources_json", "[]"), [])
        item["attachments"] = _safe_json_loads(item.pop("attachments_json", "[]"), [])
        result.append(item)
    return result


def get_message_turn_context(message_id: str) -> dict[str, Any] | None:
    """Recupera un mensaje de asistente junto con el mensaje previo del usuario y adjuntos."""
    with get_conn() as conn:
        target = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not target:
            return None
        session_row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (target["session_id"],)
        ).fetchone()
        all_msgs = conn.execute(
            """
            SELECT * FROM messages
            WHERE session_id = ?
            ORDER BY created_at ASC, rowid ASC
            """,
            (target["session_id"],),
        ).fetchall()

    prev_user: dict[str, Any] | None = None
    for row in all_msgs:
        if row["id"] == message_id:
            break
        if row["role"] == "user":
            prev_user = dict(row)

    attachments_summary = ""
    if prev_user:
        atts = _safe_json_loads(prev_user.get("attachments_json", "[]"), [])
        if atts:
            parts = []
            for att in atts:
                fname = att.get("filename", "adjunto")
                summ = att.get("summary", "")
                parts.append(f"{fname} ({summ})" if summ else fname)
            attachments_summary = "; ".join(parts)

    return {
        "message_id": target["id"],
        "session_id": target["session_id"],
        "mode": session_row["mode"] if session_row else "general",
        "user_prompt_context": prev_user["content"] if prev_user else "",
        "attachments_context": attachments_summary,
        "assistant_response_context": target["content"],
    }


# ---------------------------------------------------------------------------
# Capa 1 y 2 de Memoria: Perfil + Reglas de retroalimentación con contexto
# ---------------------------------------------------------------------------


def get_profile() -> dict[str, str]:
    """Devuelve todas las claves de perfil y entorno."""
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM profile_settings ORDER BY key ASC").fetchall()
    return {row["key"]: row["value"] for row in rows}


def update_profile(values: dict[str, str]) -> dict[str, str]:
    """Actualiza valores del perfil y entorno en SQLite."""
    now = utc_now_iso()
    with get_conn() as conn:
        for key, value in values.items():
            clean_key = key.strip()
            if not clean_key:
                continue
            conn.execute(
                """
                INSERT INTO profile_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (clean_key, str(value), now),
            )
    return get_profile()


def add_feedback_rule(
    *,
    session_id: str,
    message_id: str,
    mode: str,
    rating: str,
    rule_text: str,
    user_prompt_context: str = "",
    attachments_context: str = "",
    assistant_response_context: str = "",
) -> dict[str, Any]:
    """Guarda una regla de retroalimentación junto con el contexto completo del turno."""
    rule_id = str(uuid.uuid4())
    now = utc_now_iso()
    clean_rating = "helpful" if rating == "helpful" else "correction"
    feedback_status = "helpful" if clean_rating == "helpful" else "corrected"

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO feedback_rules (
                id, session_id, message_id, mode, rating, rule_text,
                user_prompt_context, attachments_context, assistant_response_context,
                active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                rule_id,
                session_id,
                message_id,
                mode or "general",
                clean_rating,
                rule_text.strip(),
                user_prompt_context,
                attachments_context,
                assistant_response_context,
                now,
                now,
            ),
        )
        if message_id:
            conn.execute(
                "UPDATE messages SET feedback_status = ? WHERE id = ?",
                (feedback_status, message_id),
            )
        row = conn.execute("SELECT * FROM feedback_rules WHERE id = ?", (rule_id,)).fetchone()
    return _format_rule_row(row) if row else {}


def list_feedback_rules(active_only: bool = False) -> list[dict[str, Any]]:
    """Lista reglas de retroalimentación guardadas."""
    with get_conn() as conn:
        if active_only:
            rows = conn.execute(
                "SELECT * FROM feedback_rules WHERE active = 1 ORDER BY updated_at DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM feedback_rules ORDER BY updated_at DESC"
            ).fetchall()
    return [_format_rule_row(r) for r in rows]


def get_active_rules_for_prompt(mode: str, limit: int = 8) -> list[dict[str, Any]]:
    """Obtiene reglas activas relevantes priorizando correcciones del modo actual."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM feedback_rules
            WHERE active = 1 AND TRIM(rule_text) != ''
            ORDER BY
                CASE WHEN rating = 'correction' THEN 0 ELSE 1 END ASC,
                CASE WHEN mode = ? THEN 0 ELSE 1 END ASC,
                updated_at DESC
            LIMIT ?
            """,
            (mode or "general", limit),
        ).fetchall()
    return [_format_rule_row(r) for r in rows]


def update_feedback_rule(
    rule_id: str,
    rule_text: str | None = None,
    active: bool | None = None,
) -> dict[str, Any] | None:
    """Edita el texto o estado activo de una regla de retroalimentación."""
    updates: list[str] = []
    params: list[Any] = []
    if rule_text is not None:
        updates.append("rule_text = ?")
        params.append(rule_text.strip())
    if active is not None:
        updates.append("active = ?")
        params.append(1 if active else 0)

    if not updates:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM feedback_rules WHERE id = ?", (rule_id,)).fetchone()
            return _format_rule_row(row) if row else None

    updates.append("updated_at = ?")
    params.append(utc_now_iso())
    params.append(rule_id)

    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE feedback_rules SET {', '.join(updates)} WHERE id = ?",
            params,
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM feedback_rules WHERE id = ?", (rule_id,)).fetchone()
    return _format_rule_row(row) if row else None


def delete_feedback_rule(rule_id: str) -> bool:
    """Elimina una regla de retroalimentación."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM feedback_rules WHERE id = ?", (rule_id,))
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Índice RAG
# ---------------------------------------------------------------------------


def upsert_rag_document(
    *,
    filename: str,
    filepath: str,
    file_type: str,
    file_size: int,
    chunk_count: int,
    embedding_model: str,
) -> dict[str, Any]:
    """Inserta o actualiza un documento RAG indexado."""
    now = utc_now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM rag_documents WHERE filepath = ?", (filepath,)
        ).fetchone()
        doc_id = existing["id"] if existing else str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO rag_documents (
                id, filename, filepath, file_type, file_size, chunk_count, embedding_model, indexed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(filepath) DO UPDATE SET
                filename = excluded.filename,
                file_type = excluded.file_type,
                file_size = excluded.file_size,
                chunk_count = excluded.chunk_count,
                embedding_model = excluded.embedding_model,
                indexed_at = excluded.indexed_at
            """,
            (doc_id, filename, filepath, file_type, file_size, chunk_count, embedding_model, now),
        )
        row = conn.execute("SELECT * FROM rag_documents WHERE id = ?", (doc_id,)).fetchone()
    return dict(row) if row else {}


def replace_document_chunks(document_id: str, chunks: list[dict[str, Any]]) -> None:
    """Reemplaza todos los fragmentos de un documento RAG."""
    with get_conn() as conn:
        conn.execute("DELETE FROM rag_chunks WHERE document_id = ?", (document_id,))
        for idx, chunk in enumerate(chunks):
            emb = chunk.get("embedding")
            emb_json = json.dumps(emb) if emb else ""
            conn.execute(
                """
                INSERT INTO rag_chunks (id, document_id, chunk_index, content, embedding_json, keywords)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    document_id,
                    idx,
                    chunk["content"],
                    emb_json,
                    chunk.get("keywords", ""),
                ),
            )


def list_rag_documents() -> list[dict[str, Any]]:
    """Lista todos los documentos indexados para RAG."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM rag_documents ORDER BY indexed_at DESC, filename ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_rag_document(doc_id: str) -> dict[str, Any] | None:
    """Devuelve un documento RAG por ID."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rag_documents WHERE id = ?", (doc_id,)).fetchone()
    return dict(row) if row else None


def delete_rag_document(doc_id: str) -> dict[str, Any] | None:
    """Elimina un documento RAG y devuelve sus metadatos antes de borrar."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rag_documents WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM rag_documents WHERE id = ?", (doc_id,))
    return dict(row)


def get_all_rag_chunks() -> list[dict[str, Any]]:
    """Carga fragmentos RAG junto con el nombre de su documento."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.document_id, c.chunk_index, c.content, c.embedding_json, c.keywords,
                   d.filename, d.filepath, d.embedding_model
            FROM rag_chunks c
            JOIN rag_documents d ON d.id = c.document_id
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _format_rule_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["active"] = bool(item.get("active", 1))
    return item


def _safe_json_loads(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except (json.JSONDecodeError, TypeError):
        return default
