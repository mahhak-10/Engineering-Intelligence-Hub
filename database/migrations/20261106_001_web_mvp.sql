-- Additive storage needed for uploaded files, page citations, and chat history.
ALTER TABLE public.documents
    ADD COLUMN IF NOT EXISTS document_id uuid DEFAULT gen_random_uuid(),
    ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'ready',
    ADD COLUMN IF NOT EXISTS error_message text,
    ADD COLUMN IF NOT EXISTS page_count integer,
    ADD COLUMN IF NOT EXISTS content_type text,
    ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS documents_document_id_uidx
    ON public.documents (document_id);
CREATE INDEX IF NOT EXISTS documents_content_hash_idx
    ON public.documents (content_hash);
CREATE INDEX IF NOT EXISTS documents_status_idx
    ON public.documents (status);

ALTER TABLE public.chunks
    ADD COLUMN IF NOT EXISTS page_number integer;

ALTER TABLE public.messages
    ADD COLUMN IF NOT EXISTS latency_ms integer;
