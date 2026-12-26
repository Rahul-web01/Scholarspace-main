#!/usr/bin/env python3
"""Copy the nightly search index into Postgres for the Java search API (search-api/), and exchange subject guesses.

    DATABASE_URL=postgresql://user:pass@host/db?sslmode=require python3 tools/rag/sync_postgres.py
    python3 tools/rag/sync_postgres.py subjects   # only fetch the confirmed subjects (before build_catalog.py)
    python3 tools/rag/sync_postgres.py index      # only copy the index and the subject guesses

1. Replaces files and chunks (text, OCR flag, quality, 384-number bge embedding) in one transaction,
   so the API never sees a half-copied index. The schema is created by the API's Flyway migration.
2. Stores tools/subject-suggestions.json in subject_suggestions (shown on /admin/subjects.html).
3. Writes the subjects confirmed there to tools/subject-map.tsv, which build_catalog.py reads.
Needs: pip install "psycopg[binary]" numpy
"""
import json
import os
import sqlite3
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(os.path.dirname(HERE))
DB = os.path.join(SITE, "api", "_rag", "index.db")
SUGGESTIONS = os.path.join(SITE, "tools", "subject-suggestions.json")
SUBJECT_MAP = os.path.join(SITE, "tools", "subject-map.tsv")


def vector_rows(con):
    """{chunk id: '[x,y,...]'} pgvector literals from the int8 matrix."""
    import numpy as np
    data = dict(con.execute("SELECT name, data FROM embeddings"))
    scales = np.frombuffer(data["scales"], dtype=np.float32)
    mat = np.frombuffer(data["vectors"], dtype=np.int8).reshape(len(scales), -1).astype(np.float32) * scales[:, None]
    return {i + 1: "[" + ",".join(f"{x:.5f}" for x in row) + "]" for i, row in enumerate(mat)}


def sync_index(pg, con):
    vecs = vector_rows(con)
    with pg.cursor() as cur:
        cur.execute("TRUNCATE chunks, files")
        with cur.copy("COPY files (id, subject_id, subject, course, title, kind) FROM STDIN") as cp:
            for row in con.execute("SELECT id, subject_id, subject, course, title, kind FROM files"):
                cp.write_row(row)
        with cur.copy("COPY chunks (id, file_id, page, text, label, ocr, quality, embedding) FROM STDIN") as cp:
            for cid, fid, page, blob, ocr, q, title, subject in con.execute(
                    "SELECT c.id, c.file_id, c.page, c.text, c.ocr, c.quality, f.title, f.subject "
                    "FROM chunks c JOIN files f ON f.id = c.file_id"):
                text = zlib.decompress(blob).decode("utf8").replace("\x00", " ")
                cp.write_row((cid, fid, page, text, f"{title} {subject}", bool(ocr), q, vecs.get(cid)))
        # BM25 needs each lexeme's document frequency, the number of passages and their average length
        cur.execute("TRUNCATE term_stats")
        cur.execute("INSERT INTO term_stats SELECT word, ndoc FROM ts_stat('SELECT tsv FROM chunks')")
        cur.execute("INSERT INTO sync_state SELECT 'n_docs', count(*)::text FROM chunks "
                    "UNION ALL SELECT 'avg_len', avg(length(tsv))::text FROM chunks "
                    "UNION ALL SELECT 'index_synced_at', now()::text "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
        n = con.execute("SELECT count(*) FROM chunks").fetchone()[0]
    print(f"synced {n} passages to Postgres")


def sync_suggestions(pg):
    items = json.load(open(SUGGESTIONS, encoding="utf8")) if os.path.exists(SUGGESTIONS) else []
    with pg.cursor() as cur:
        cur.execute("DELETE FROM subject_suggestions")
        for it in items:
            cur.execute("INSERT INTO subject_suggestions (file_id, path, suggestions) VALUES (%s, %s, %s)",
                        (it["fileId"], it["path"], json.dumps(it["suggestions"])))
        # a confirmed file that is now linked no longer needs its mapping row in the admin list, but keep the
        # mapping itself: build_catalog.py needs it every night
    print(f"stored {len(items)} subject suggestion(s)")


def fetch_subject_map(pg):
    with pg.cursor() as cur:
        cur.execute("SELECT file_id, subject_id FROM subject_mapping ORDER BY file_id")
        rows = cur.fetchall()
    with open(SUBJECT_MAP, "w", encoding="utf8") as f:
        f.write("file_id\tsubject_id\n")
        for fid, sid in rows:
            f.write(f"{fid}\t{sid}\n")
    print(f"{len(rows)} confirmed subject choice(s) -> tools/subject-map.tsv")


def main():
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set: skipping the Postgres sync")
        return 0
    import psycopg
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    con = sqlite3.connect(DB)
    with psycopg.connect(url) as pg:
        if mode in ("all", "subjects"):
            fetch_subject_map(pg)
        if mode in ("all", "index"):
            sync_index(pg, con)
            sync_suggestions(pg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
