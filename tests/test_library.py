import pytest

from backend import library
from backend.library import UploadError, parse_multipart_upload


def multipart(filename, media_type, payload):
    boundary = "eih-test-boundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        f"Content-Type: {media_type}\r\n\r\n"
    ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    return f"multipart/form-data; boundary={boundary}", body


def test_accepts_utf8_markdown_and_sanitizes_filename():
    ct, body = multipart("engineering notes.md", "text/markdown", b"# Hello\n")
    name, suffix, media_type, content = parse_multipart_upload(ct, body)
    assert name == "engineering_notes.md"
    assert suffix == ".md"
    assert content == b"# Hello\n"


@pytest.mark.parametrize("filename,media_type,data", [
    ("x.pdf", "application/pdf", b"plain text"),
    ("x.txt", "application/pdf", b"hello"),
    ("../x.txt", "text/plain", b"hello"),
    ("x.exe", "application/octet-stream", b"MZ"),
    ("x.txt", "text/plain", b"\xff"),
    ("x.txt", "text/plain", b"PK\x03\x04archive"),
])
def test_rejects_mismatched_or_unsafe_uploads(filename, media_type, data):
    ct, body = multipart(filename, media_type, data)
    with pytest.raises(UploadError):
        parse_multipart_upload(ct, body)


def test_rejects_oversized_upload():
    ct, body = multipart("x.txt", "text/plain", b"a" * (10 * 1024 * 1024 + 1))
    with pytest.raises(UploadError, match="10 MB"):
        parse_multipart_upload(ct, body)


def test_delete_document_removes_only_upload_chunks_and_document(monkeypatch):
    state = {"documents": {"upload-id": {"source_path": "uploads/hash/file.txt", "repo": "uploads"},
                            "corpus-id": {"source_path": "knowledge_base/repo/docs/a.md", "repo": "requests"}},
             "chunks": {"u1": "uploads/hash/file.txt", "c1": "knowledge_base/repo/docs/a.md"}}

    class Cursor:
        rowcount = 0
        description = [("source_path",)]
        result = None
        def execute(self, sql, params):
            if sql.startswith("SELECT source_path"):
                doc = state["documents"].get(params[0])
                self.result = (doc["source_path"],) if doc and doc["repo"] == "uploads" else None
            elif sql.startswith("DELETE FROM public.chunks"):
                doomed = [key for key, path in state["chunks"].items() if path == params[0]]
                for key in doomed: del state["chunks"][key]
            elif sql.startswith("DELETE FROM public.documents"):
                doc = state["documents"].get(params[0])
                if doc and doc["repo"] == "uploads" and doc["source_path"].startswith("uploads/"):
                    del state["documents"][params[0]]; self.rowcount = 1
        def fetchone(self): return self.result
        def close(self): pass

    class Connection:
        def cursor(self): return Cursor()
        def commit(self): pass
        def rollback(self): pass
        def close(self): pass

    monkeypatch.setattr(library, "get_connection", Connection)
    assert library.delete_document("upload-id") is True
    assert "upload-id" not in state["documents"]
    assert "u1" not in state["chunks"]
    assert "corpus-id" in state["documents"]
    assert "c1" in state["chunks"]
