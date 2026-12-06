"""Conversation persistence. Message bodies are bounded and history is capped."""
from backend.db import get_connection

MAX_HISTORY_MESSAGES = 12
_FILTER_METADATA_FIELDS = {"repo", "doc_type", "source_path"}
_FILTER_METADATA_DOC_TYPES = {"doc", "code", "issue", "incident"}


def _is_valid_filter_metadata(filters):
    """Accept only the validated scope shape; missing/malformed stays unknown."""
    if type(filters) is not dict or not filters.keys() <= _FILTER_METADATA_FIELDS:
        return False
    for name, value in filters.items():
        if name == "doc_type":
            if type(value) is not str or value not in _FILTER_METADATA_DOC_TYPES:
                return False
        elif type(value) is not str or not value.strip():
            return False
    return True


def ensure_conversation(conversation_id, question):
    conn = get_connection(); cur = conn.cursor()
    try:
        if conversation_id:
            cur.execute("SELECT id FROM public.conversations WHERE id=%s", (conversation_id,))
            if not cur.fetchone():
                raise LookupError("Conversation not found")
            return str(conversation_id)
        cur.execute("INSERT INTO public.conversations (title) VALUES (%s) RETURNING id", (question[:80],))
        result = str(cur.fetchone()[0]); conn.commit(); return result
    except Exception:
        conn.rollback(); raise
    finally:
        cur.close(); conn.close()


def get_history(conversation_id):
    if not conversation_id: return []
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("SELECT role, content FROM public.messages WHERE conversation_id=%s ORDER BY created_at DESC, id DESC LIMIT %s", (conversation_id, MAX_HISTORY_MESSAGES))
        return [{"role": r[0], "content": r[1]} for r in reversed(cur.fetchall())]
    finally:
        cur.close(); conn.close()


def save_exchange(
    conversation_id, question, answer, citations, sources, latency_ms,
    retrieval_mode=None, insufficient_evidence=None, filters=None,
):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("INSERT INTO public.messages (conversation_id, role, content) VALUES (%s,'user',%s)", (conversation_id, question))
        import json
        citation_data = {"indices": citations, "sources": sources}
        if retrieval_mode is not None:
            citation_data["retrieval_mode"] = retrieval_mode
        if isinstance(insufficient_evidence, bool):
            citation_data["insufficient_evidence"] = insufficient_evidence
        if _is_valid_filter_metadata(filters):
            # An explicit empty object records a known unfiltered answer.
            citation_data["filters"] = filters
        try:
            cur.execute("INSERT INTO public.messages (conversation_id, role, content, citations, latency_ms) VALUES (%s,'assistant',%s,%s::jsonb,%s)", (conversation_id, answer, json.dumps(citation_data), latency_ms))
        except Exception as exc:
            if getattr(exc, "sqlstate", None) != "42703" and "latency_ms" not in str(exc).lower():
                raise
            conn.rollback()
            cur.execute("INSERT INTO public.messages (conversation_id, role, content) VALUES (%s,'user',%s)", (conversation_id, question))
            citation_data["latency_ms"] = latency_ms
            cur.execute("INSERT INTO public.messages (conversation_id, role, content, citations) VALUES (%s,'assistant',%s,%s::jsonb)", (conversation_id, answer, json.dumps(citation_data)))
        cur.execute("UPDATE public.conversations SET updated_at=now() WHERE id=%s", (conversation_id,))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        cur.close(); conn.close()


def list_conversations():
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("""SELECT c.id, c.title, c.created_at, c.updated_at,
                          (SELECT content FROM public.messages m WHERE m.conversation_id=c.id AND m.role='user' ORDER BY m.created_at LIMIT 1) preview
                       FROM public.conversations c ORDER BY c.updated_at DESC LIMIT 100""")
        return [dict(zip((d[0] for d in cur.description), r)) for r in cur.fetchall()]
    finally:
        cur.close(); conn.close()


def rename_conversation(conversation_id, title):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("UPDATE public.conversations SET title=%s, updated_at=now() WHERE id=%s", (title[:120], conversation_id))
        conn.commit(); return cur.rowcount > 0
    finally:
        cur.close(); conn.close()


def delete_conversation(conversation_id):
    conn = get_connection(); cur = conn.cursor()
    try:
        cur.execute("DELETE FROM public.conversations WHERE id=%s", (conversation_id,))
        conn.commit(); return cur.rowcount > 0
    finally:
        cur.close(); conn.close()
