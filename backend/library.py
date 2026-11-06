"""Upload parsing and document-library persistence helpers."""
import hashlib
import json
import re
import uuid
from email import policy
from email.parser import BytesParser
from pathlib import PurePosixPath, PureWindowsPath

from backend.db import get_connection

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class UploadError(ValueError):
    pass


def parse_multipart_upload(content_type: str, body: bytes):
    if len(body) > MAX_UPLOAD_BYTES:
        raise UploadError("File exceeds the 10 MB upload limit.")
    if not content_type.lower().startswith("multipart/form-data;"):
        raise UploadError("Upload must use multipart/form-data.")
    try:
        header = content_type.encode("ascii", "strict")
    except UnicodeEncodeError as exc:
        raise UploadError("Malformed multipart content type.") from exc
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + header + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    if not message.is_multipart():
        raise UploadError("Malformed multipart upload.")
    file_parts = [part for part in message.iter_parts() if part.get_filename() is not None]
    if len(file_parts) != 1:
        raise UploadError("Upload exactly one file.")
    part = file_parts[0]
    raw_name = part.get_filename()
    if PurePosixPath(raw_name).name != raw_name or PureWindowsPath(raw_name).name != raw_name or "/" in raw_name or "\\" in raw_name:
        raise UploadError("Filename must not contain path components.")
    filename = SAFE_FILENAME.sub("_", raw_name).strip("._")[:120]
    if not filename:
        raise UploadError("Filename is invalid.")
    suffix = PureWindowsPath(filename).suffix.lower()
    payload = part.get_payload(decode=True) or b""
    if not payload:
        raise UploadError("File is empty.")
    declared_type = (part.get_content_type() or "").lower()
    if suffix == ".pdf":
        if declared_type != "application/pdf" or not payload.startswith(b"%PDF-"):
            raise UploadError("PDF content type or signature is invalid.")
    elif suffix in {".txt", ".md"}:
        expected_type = "text/markdown" if suffix == ".md" else "text/plain"
        if declared_type not in {expected_type, "application/octet-stream"}:
            raise UploadError("Text file content type does not match its extension.")
        if b"\x00" in payload:
            raise UploadError("Text file contains binary data.")
        if payload.startswith((b"MZ", b"PK\x03\x04", b"\x7fELF", b"\x89PNG", b"\xff\xd8\xff", b"Rar!", b"7z\xbc\xaf\x27\x1c")):
            raise UploadError("File signature does not match a text document.")
        try:
            decoded = payload.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadError("Text file must be UTF-8 encoded.") from exc
        controls = sum(ord(char) < 32 and char not in "\t\n\r\f" for char in decoded)
        if decoded and controls / len(decoded) > 0.01:
            raise UploadError("Text file contains binary control bytes.")
    else:
        raise UploadError("Only PDF, TXT, and Markdown files are supported.")
    return filename, suffix, declared_type, payload


def create_document(filename, payload, content_type):
    digest = hashlib.sha256(payload).hexdigest()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("SELECT document_id, status FROM public.documents WHERE content_hash = %s AND repo='uploads' LIMIT 1", (digest,))
        existing = cur.fetchone()
        if existing:
            conn.commit()
            return {"id": str(existing[0]), "status": existing[1], "duplicate": True}
        source_path = f"uploads/{digest}/{filename}"
        document_id = str(uuid.uuid4())
        cur.execute(
            """INSERT INTO public.documents
               (source_path, repo, doc_type, content_hash, document_id, status, content_type, updated_at)
               VALUES (%s, 'uploads', 'doc', %s, %s, 'queued', %s, now())""",
            (source_path, digest, document_id, content_type),
        )
        conn.commit()
        return {"id": document_id, "status": "queued", "duplicate": False, "source_path": source_path}
    finally:
        cur.close()
        conn.close()


def _extract_pages(payload, suffix):
    if suffix == ".pdf":
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError("PDF indexing requires PyMuPDF (install the project dependencies).") from exc
        try:
            pdf = fitz.open(stream=payload, filetype="pdf")
            if pdf.needs_pass:
                raise UploadError("Encrypted PDFs are not supported.")
            return [(index + 1, page.get_text("text")) for index, page in enumerate(pdf)]
        except UploadError:
            raise
        except Exception as exc:
            raise UploadError("PDF is corrupt or could not be read.") from exc
    return [(None, payload.decode("utf-8-sig"))]


def index_document(document_id, source_path, payload, suffix, embedding_client):
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE public.documents SET status='indexing', error_message=NULL, updated_at=now() WHERE document_id=%s", (document_id,))
        conn.commit()
        from backend.ingest.docs import chunk_document
        pages = _extract_pages(payload, suffix)
        records = []
        for page_no, text in pages:
            if not text.strip():
                continue
            chunks = chunk_document(text, ".md" if suffix == ".md" else ".rst")
            for chunk in chunks:
                value = chunk["text"]
                key = hashlib.sha256(f"{source_path}\0{page_no}\0{value}".encode()).hexdigest()
                records.append((key, hashlib.sha256(value.encode()).hexdigest(), source_path, "doc", "uploads", chunk.get("heading_path"), None, None, None, page_no, value))
        if not records:
            raise UploadError("No extractable text was found in the file.")
        vectors = embedding_client.embed([row[-1] for row in records])
        for row, vector in zip(records, vectors):
            cur.execute(
                """INSERT INTO public.chunks
                   (chunk_id, content_hash, source_path, doc_type, repo, heading_path, symbol,
                    start_line, end_line, page_number, text, embedding)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)
                   ON CONFLICT (chunk_id) DO NOTHING""",
                (*row, json.dumps(vector)),
            )
        cur.execute("UPDATE public.documents SET status='ready', page_count=%s, updated_at=now() WHERE document_id=%s", (len(pages) if suffix == ".pdf" else None, document_id))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        cur.execute("UPDATE public.documents SET status='failed', error_message=%s, updated_at=now() WHERE document_id=%s", (str(exc)[:500], document_id))
        conn.commit()
        raise
    finally:
        cur.close()
        conn.close()


def list_documents():
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("""SELECT document_id, source_path, repo, doc_type, content_hash, status,
                             error_message, page_count, indexed_at AS created_at, updated_at
                      FROM public.documents WHERE repo='uploads' ORDER BY updated_at DESC""")
        return [dict(zip((d[0] for d in cur.description), row)) for row in cur.fetchall()]
    finally:
        cur.close(); conn.close()


def document_status(document_id):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("SELECT document_id, source_path, status, error_message, page_count FROM public.documents WHERE document_id=%s AND repo='uploads'", (document_id,))
        row = cur.fetchone()
        return dict(zip((d[0] for d in cur.description), row)) if row else None
    finally:
        cur.close(); conn.close()


def delete_document(document_id):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("SELECT source_path FROM public.documents WHERE document_id=%s AND repo='uploads' AND source_path LIKE 'uploads/%' FOR UPDATE", (document_id,))
        row = cur.fetchone()
        if not row:
            return False
        cur.execute("DELETE FROM public.chunks WHERE source_path=%s", (row[0],))
        cur.execute("DELETE FROM public.documents WHERE document_id=%s AND repo='uploads' AND source_path LIKE 'uploads/%'", (document_id,))
        conn.commit()
        return True
    except Exception:
        conn.rollback(); raise
    finally:
        cur.close(); conn.close()


def get_document_by_id(document_id):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("SELECT document_id, source_path, content_hash, status FROM public.documents WHERE document_id=%s AND repo='uploads'", (document_id,))
        row = cur.fetchone()
        return dict(zip((d[0] for d in cur.description), row)) if row else None
    finally:
        cur.close(); conn.close()
