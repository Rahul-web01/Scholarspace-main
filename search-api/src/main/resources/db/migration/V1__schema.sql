-- ScholarSpace search schema. Filled every night by site/tools/rag/sync_postgres.py from the SQLite index.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE files (
    id          TEXT PRIMARY KEY,          -- Google Drive file id
    subject_id  TEXT NOT NULL,
    subject     TEXT NOT NULL,
    course      TEXT NOT NULL,
    title       TEXT NOT NULL,
    kind        TEXT NOT NULL              -- notes, papers, practice, books, syllabus
);

CREATE TABLE chunks (
    id          INTEGER PRIMARY KEY,       -- same id as in index.db
    file_id     TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    page        INTEGER NOT NULL,
    text        TEXT NOT NULL,
    label       TEXT NOT NULL,             -- file title + subject name, searched with the text
    ocr         BOOLEAN NOT NULL DEFAULT FALSE,
    quality     REAL NOT NULL DEFAULT 1,   -- share of real words; noisy OCR ranks lower
    tsv         TSVECTOR GENERATED ALWAYS AS (
                    setweight(to_tsvector('english', label), 'B') || setweight(to_tsvector('english', text), 'A')
                ) STORED,
    embedding   VECTOR(${embedding_dim})       -- bge-small-en-v1.5, unit length
);
CREATE INDEX chunks_file ON chunks(file_id);
CREATE INDEX chunks_tsv ON chunks USING GIN (tsv);
CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);

-- Automatic subject mapping: guesses for files no subject owns yet, and the choices confirmed in /admin
CREATE TABLE subject_suggestions (
    file_id     TEXT PRIMARY KEY,
    path        TEXT NOT NULL,
    suggestions JSONB NOT NULL,            -- [{subject, name, score, confidence, why}]
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE subject_mapping (
    file_id      TEXT PRIMARY KEY,
    subject_id   TEXT NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Document frequency of every lexeme, for BM25 ranking (filled by the nightly sync from ts_stat)
CREATE TABLE term_stats (
    lexeme  TEXT PRIMARY KEY,
    ndoc    INTEGER NOT NULL
);

CREATE TABLE sync_state (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
