-- Preserve the existing English FTS column/index and add an identifier-friendly
-- projection for opt-in keyword retrieval. The simple dictionary avoids English
-- stemming of error codes and API identifiers.
ALTER TABLE public.chunks
    ADD COLUMN IF NOT EXISTS fts_simple tsvector
    GENERATED ALWAYS AS (
        setweight(to_tsvector('simple', coalesce(repo, '')), 'A') ||
        setweight(to_tsvector('simple', coalesce(source_path, '')), 'A') ||
        setweight(to_tsvector('simple', coalesce(heading_path, '')), 'B') ||
        setweight(to_tsvector('simple', coalesce(symbol, '')), 'A') ||
        setweight(to_tsvector('simple', text), 'C')
    ) STORED;

CREATE INDEX IF NOT EXISTS chunks_fts_simple_gin
    ON public.chunks USING gin (fts_simple);
