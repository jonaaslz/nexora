"""Motor RAG local para Nexora (PDF y texto plano + embeddings Ollama + fallback léxico)."""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
import requests
from pypdf import PdfReader

from backend.database import (
    delete_rag_document,
    get_all_rag_chunks,
    list_rag_documents,
    replace_document_chunks,
    resolve_project_path,
    upsert_rag_document,
)

SUPPORTED_DOC_EXTENSIONS = {".pdf", ".txt", ".md", ".log", ".cfg", ".conf", ".json", ".csv"}

SPANISH_STOPWORDS = {
    "de", "la", "que", "el", "en", "y", "a", "los", "del", "se", "las", "por", "un",
    "para", "con", "no", "una", "su", "al", "lo", "como", "mas", "pero", "sus", "le",
    "ya", "o", "este", "si", "porque", "esta", "entre", "cuando", "muy", "sin", "sobre",
    "tambien", "me", "hasta", "hay", "donde", "quien", "desde", "todo", "nos", "durante",
    "todos", "uno", "les", "ni", "contra", "otros", "ese", "eso", "ante", "ellos", "e",
    "esto", "mi", "antes", "algunos", "que", "unos", "yo", "otro", "otras", "otra", "el",
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "into",
}


def get_docs_dir() -> Path:
    docs_dir = resolve_project_path("NEXORA_DOCS_DIR", "./docs")
    docs_dir.mkdir(parents=True, exist_ok=True)
    return docs_dir


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _tokenize(text: str) -> list[str]:
    norm = _normalize_text(text)
    tokens = re.findall(r"[a-z0-9_./:-]{2,}", norm)
    return [t for t in tokens if t not in SPANISH_STOPWORDS]


def extract_text_from_file(filepath: Path) -> str:
    """Extrae texto limpio de PDF o archivos de texto/configuración."""
    ext = filepath.suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(str(filepath))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Página {idx}]\n{txt}")
        return "\n\n".join(pages)

    if ext in SUPPORTED_DOC_EXTENSIONS:
        try:
            return filepath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return filepath.read_text(encoding="latin-1", errors="replace")

    raise ValueError(f"Extensión documental no soportada: {ext}")


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    """Divide texto en fragmentos coherentes con solapamiento."""
    cleaned = re.sub(r"\r\n?", "\n", text or "").strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush_chunk(block: str) -> None:
        block = block.strip()
        if block:
            chunks.append(block)

    for para in paragraphs:
        if len(para) > chunk_size:
            if current:
                flush_chunk(current)
                current = ""
            start = 0
            step = max(200, chunk_size - overlap)
            while start < len(para):
                piece = para[start : start + chunk_size].strip()
                flush_chunk(piece)
                start += step
            continue

        candidate = f"{current}\n\n{para}".strip() if current else para
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            flush_chunk(current)
            tail = current[-overlap:] if overlap > 0 and len(current) > overlap else ""
            current = f"{tail}\n\n{para}".strip() if tail else para
            if len(current) > chunk_size:
                current = para

    if current:
        flush_chunk(current)

    return chunks


def _request_ollama_embedding(text: str, ollama_url: str, embed_model: str) -> list[float] | None:
    url = f"{ollama_url.rstrip('/')}/api/embeddings"
    try:
        resp = requests.post(
            url,
            json={"model": embed_model, "prompt": text[:4000]},
            timeout=2.5,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        emb = data.get("embedding")
        if isinstance(emb, list) and emb:
            return [float(x) for x in emb]
        return None
    except requests.RequestException:
        return None


def index_file(filepath: Path, ollama_url: str | None = None) -> dict[str, Any]:
    """Extrae, trocea e indexa un archivo en SQLite (embeddings o fallback léxico)."""
    resolved = filepath.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"No existe el archivo: {resolved}")

    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_DOC_EXTENSIONS:
        raise ValueError(f"Formato no soportado para RAG: {ext}")

    raw_text = extract_text_from_file(resolved)
    pieces = chunk_text(raw_text)
    if not pieces:
        pieces = [f"(Documento vacío o sin texto extraíble: {resolved.name})"]

    base_url = (ollama_url or os.environ.get("OLLAMA_URL", "http://localhost:11434")).strip()
    embed_model = os.environ.get("NEXORA_EMBED_MODEL", "nomic-embed-text").strip() or "nomic-embed-text"

    embeddings_available = True
    used_model = ""
    chunk_records: list[dict[str, Any]] = []

    for piece in pieces:
        emb: list[float] | None = None
        if embeddings_available:
            emb = _request_ollama_embedding(piece, base_url, embed_model)
            if emb is None:
                # Si falla el primer intento (ej. modelo no descargado o Ollama apagado),
                # cambiamos inmediatamente a modo léxico para el resto del archivo.
                embeddings_available = False
            else:
                used_model = embed_model

        tokens = _tokenize(piece)
        unique_kw = " ".join(dict.fromkeys(tokens))[:600]
        chunk_records.append(
            {
                "content": piece,
                "embedding": emb,
                "keywords": unique_kw,
            }
        )

    doc = upsert_rag_document(
        filename=resolved.name,
        filepath=str(resolved),
        file_type=ext.lstrip("."),
        file_size=resolved.stat().st_size,
        chunk_count=len(chunk_records),
        embedding_model=used_model or "lexical",
    )
    replace_document_chunks(doc["id"], chunk_records)
    return doc


def reindex_docs_directory(ollama_url: str | None = None) -> dict[str, Any]:
    """Escanea ./docs/, limpia archivos borrados e indexa los documentos soportados."""
    docs_dir = get_docs_dir()
    existing_docs = list_rag_documents()

    # Eliminar registros de docs dentro de docs_dir que ya no existan en disco
    docs_dir_resolved = docs_dir.resolve()
    removed = 0
    for doc in existing_docs:
        p = Path(doc["filepath"])
        try:
            is_inside = p.resolve().is_relative_to(docs_dir_resolved)
        except Exception:
            is_inside = False
        if is_inside and not p.is_file():
            delete_rag_document(doc["id"])
            removed += 1

    indexed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for candidate in sorted(docs_dir.rglob("*")):
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() not in SUPPORTED_DOC_EXTENSIONS:
            continue
        try:
            doc = index_file(candidate, ollama_url=ollama_url)
            indexed.append(doc)
        except Exception as exc:
            errors.append({"filename": candidate.name, "error": str(exc)})

    return {
        "docs_dir": str(docs_dir),
        "indexed_count": len(indexed),
        "removed_stale": removed,
        "documents": indexed,
        "errors": errors,
    }


def _lexical_score(query_tokens: list[str], query_norm: str, chunk_text_val: str, keywords: str) -> float:
    if not query_tokens:
        return 0.0
    haystack = _normalize_text(chunk_text_val)
    kw_set = set(keywords.split()) if keywords else set(_tokenize(chunk_text_val))

    matches = 0.0
    for tok in query_tokens:
        if tok in kw_set:
            matches += 1.0
        elif tok in haystack:
            matches += 0.65

    base = matches / math.sqrt(len(query_tokens) + 1.0)
    if len(query_norm) >= 4 and query_norm in haystack:
        base += 0.45
    return base


def retrieve_relevant_chunks(
    query: str,
    top_k: int | None = None,
    ollama_url: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Recupera los fragmentos más relevantes por coseno NumPy o fallback léxico."""
    clean_query = (query or "").strip()
    if not clean_query:
        return [], "none"

    k = top_k or int(os.environ.get("NEXORA_RAG_TOP_K", "4"))
    all_chunks = get_all_rag_chunks()
    if not all_chunks:
        return [], "empty"

    base_url = (ollama_url or os.environ.get("OLLAMA_URL", "http://localhost:11434")).strip()
    embed_model = os.environ.get("NEXORA_EMBED_MODEL", "nomic-embed-text").strip() or "nomic-embed-text"

    query_tokens = _tokenize(clean_query)
    query_norm = _normalize_text(clean_query)

    # Comprobar si hay chunks con embeddings válidos
    query_emb = _request_ollama_embedding(clean_query, base_url, embed_model)
    emb_rows: list[tuple[dict[str, Any], list[float]]] = []
    if query_emb is not None:
        q_dim = len(query_emb)
        for row in all_chunks:
            raw_emb = row.get("embedding_json") or ""
            if not raw_emb:
                continue
            try:
                vec = json.loads(raw_emb)
                if isinstance(vec, list) and len(vec) == q_dim:
                    emb_rows.append((row, vec))
            except (json.JSONDecodeError, TypeError):
                continue

    scored: list[dict[str, Any]] = []
    method = "lexical"

    if query_emb is not None and len(emb_rows) == len(all_chunks) and emb_rows:
        method = "embedding"
        q_vec = np.array(query_emb, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_vec)) + 1e-10
        mat = np.array([v for _, v in emb_rows], dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1) * q_norm + 1e-10
        cosines = np.dot(mat, q_vec) / norms

        for (row, _), cos_val in zip(emb_rows, cosines.tolist()):
            lex = _lexical_score(query_tokens, query_norm, row["content"], row.get("keywords", ""))
            # Pequeño refuerzo léxico para términos técnicos exactos (comandos, rutas, siglas)
            combined = float(cos_val) + 0.12 * min(1.0, lex)
            if combined > 0.15:
                scored.append(
                    {
                        "document_id": row["document_id"],
                        "filename": row["filename"],
                        "chunk_index": row["chunk_index"],
                        "content": row["content"],
                        "score": round(combined, 4),
                        "method": "embedding",
                    }
                )
    else:
        method = "lexical"
        for row in all_chunks:
            lex = _lexical_score(query_tokens, query_norm, row["content"], row.get("keywords", ""))
            if lex > 0.12:
                scored.append(
                    {
                        "document_id": row["document_id"],
                        "filename": row["filename"],
                        "chunk_index": row["chunk_index"],
                        "content": row["content"],
                        "score": round(lex, 4),
                        "method": "lexical",
                    }
                )

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:k], method
