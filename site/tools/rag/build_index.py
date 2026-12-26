#!/usr/bin/env python3
"""Step 2 of Ask Notes: turn the extracted text into the SQLite search index used by api/search.py.

    python3 tools/rag/extract_text.py && python3 tools/rag/build_index.py

Output: api/_rag/index.db (not in Git: the nightly Action publishes it as the "search-index" release asset) with
  files(id, subject_id, subject, course, title, kind)  one row per published file that has usable text
  chunks(id, file_id, page, text, ocr, quality)  ~1,000-character passages; text is zlib-compressed;
                                                 ocr = 1 when the text was read from a scanned page by OCR;
                                                 quality = share of real words (0-1), used to rank noisy OCR lower
  chunks_fts                                     SQLite FTS5 full-text index over chunk text + file/subject names
  embeddings(name, data)                         'vectors': int8 matrix [chunks x 384] of bge-small-en-v1.5
                                                 embeddings, row i = chunk id i + 1; 'scales': float32 per row
  meta(key, value)                               model name, dimensions, counts
Embeddings already computed for the same passage text are reused from tools/rag/.model/cache.npz, so a nightly run
only embeds new passages (the first full run takes about 50 minutes on a laptop CPU).
Pages whose "text" is mostly OCR noise (common in scanned handwriting) are dropped, and so are single passages
that are mostly noise.
"""
import collections
import hashlib
import json
import os
import re
import sqlite3
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(os.path.dirname(HERE))
CACHE = os.path.join(HERE, ".cache")
OUT = os.path.join(SITE, "api", "_rag", "index.db")
CHUNK = 1000      # target characters per passage
MIN_PAGE = 120    # characters; shorter pages are cover pages or blanks
WORD = re.compile(r"[a-z]{3,}")

MIN_QUALITY_OCR = 0.4  # passages read by OCR with fewer real words than this are dropped
MODEL_DIR = os.environ.get("EMBED_MODEL_DIR", os.path.join(HERE, ".model"))

sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(SITE, "api", "_rag"))
import embed  # noqa: E402


def vocabulary(texts):
    words = set()
    for path in ("/usr/share/dict/words", "/usr/share/dict/american-english"):
        if os.path.exists(path):
            words |= {w.strip().lower() for w in open(path, encoding="utf8", errors="ignore")}
    seen_in = collections.Counter()
    for pages in texts.values():  # technical words used in several files count as real words too
        seen_in.update({w for p in pages for w in WORD.findall(p.lower())})  # (OCR typos rarely repeat across 4 files)
    return words | {w for w, n in seen_in.items() if n >= 4}


def quality(text, vocab):
    """Share of the passage's words that are real words (0-1). Clean typed text scores ~0.9, OCR noise < 0.4."""
    toks = WORD.findall(text.lower())
    return round(sum(t in vocab for t in toks) / len(toks), 3) if toks else 0.0


def readable(page, vocab, ocr=False):
    toks = WORD.findall(page.lower())
    if ocr:  # handwriting OCR is noisy; keep the page if enough real words came through for search
        return len(toks) >= 8 and sum(t in vocab for t in toks) / len(toks) >= 0.45
    return len(toks) >= 15 and sum(t in vocab for t in toks) / len(toks) >= 0.6


def chunks_of(page):
    """Split a page into ~CHUNK-character passages at sentence or line boundaries."""
    parts = re.split(r"(?<=[.!?:;])\s+|\n+", page)
    out, cur = [], ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(cur) + len(part) > CHUNK and len(cur) > CHUNK * 0.4:
            out.append(cur.strip()); cur = ""
        cur += part + " "
    if cur.strip():
        if out and len(cur) < CHUNK * 0.3:
            out[-1] += " " + cur.strip()
        else:
            out.append(cur.strip())
    return out


def text_key(text):
    return hashlib.sha1(text.encode("utf8")).hexdigest()[:16]


def load_cache(path):
    import numpy as np
    if not os.path.exists(path):
        return {}
    data = np.load(path)
    return dict(zip(data["keys"].tolist(), data["vectors"]))


def save_cache(path, cache):
    import numpy as np
    keys = sorted(cache)
    np.savez(path + ".tmp.npz", keys=np.array(keys), vectors=np.stack([cache[k] for k in keys]).astype(np.float16)
             if keys else np.zeros((0, embed.DIM), np.float16))
    os.replace(path + ".tmp.npz", path)


def embed_all(texts, model_dir=MODEL_DIR, encoder=None):
    """float32 [len(texts) x DIM] unit vectors; reuses cached vectors for unchanged text."""
    import numpy as np
    cache_path = os.path.join(model_dir, "cache.npz")
    cache = load_cache(cache_path)
    keys = [text_key(t) for t in texts]
    missing = sorted({k: t for k, t in zip(keys, texts) if k not in cache}.items())
    if missing:
        encoder = encoder or embed.Encoder(embed.download_model(model_dir))
        for start in range(0, len(missing), 2048):
            part = missing[start:start + 2048]
            for (k, _), v in zip(part, encoder.passages([t for _, t in part])):
                cache[k] = v
            print(f"  embedded {min(start + 2048, len(missing))} of {len(missing)} new passages", flush=True)
    used = {k: cache[k] for k in keys}  # forget passages that are gone
    save_cache(cache_path, used)
    return np.stack([used[k] for k in keys]).astype(np.float32) if keys else np.zeros((0, embed.DIM), np.float32)


def write_embeddings(db, texts, **kwargs):
    q, scales = embed.quantize_matrix(embed_all(texts, **kwargs))
    db.execute("CREATE TABLE embeddings(name TEXT PRIMARY KEY, data BLOB)")
    db.execute("INSERT INTO embeddings VALUES ('vectors', ?)", (q.tobytes(),))
    db.execute("INSERT INTO embeddings VALUES ('scales', ?)", (scales.tobytes(),))
    db.executemany("INSERT INTO meta VALUES (?,?)", [("model", embed.MODEL_REPO), ("dim", str(embed.DIM)),
                                                     ("vectors", str(len(texts)))])


def main():
    from rag.extract_text import catalog, published_files
    cat = catalog()
    programs = {p["id"]: p for p in cat["programs"]}
    years = {1: "1st Year", 2: "2nd Year", 3: "3rd Year", 4: "4th Year"}
    files, subjects = {}, {}
    for s in cat["subjects"]:
        p = programs.get(s["program"], {})
        course = p.get("name", "") + (" · " + years[s["year"]] if s.get("year") else "")
        subjects[s["id"]] = (s["name"], course)
    for f in published_files():  # site files plus approved student uploads
        if f["subject"] in subjects:
            name, course = subjects[f["subject"]]
            files[f["id"]] = (f["subject"], name, course, f["t"], f["k"])
    texts, ocr_pages = {}, {}
    for fid in files:
        path = os.path.join(CACHE, fid + ".json")
        if os.path.exists(path):
            data = json.load(open(path, encoding="utf8"))
            texts[fid], ocr_pages[fid] = data["pages"], set(data.get("ocr", []))
    vocab = vocabulary(texts)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    if os.path.exists(OUT):
        os.remove(OUT)
    db = sqlite3.connect(OUT)
    db.executescript("""
        CREATE TABLE files(id TEXT PRIMARY KEY, subject_id TEXT, subject TEXT, course TEXT, title TEXT, kind TEXT);
        CREATE TABLE chunks(id INTEGER PRIMARY KEY, file_id TEXT, page INTEGER, text BLOB, ocr INTEGER, quality REAL);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE INDEX chunks_file ON chunks(file_id);
        CREATE VIRTUAL TABLE chunks_fts USING fts5(body, label, content='', tokenize='porter unicode61 remove_diacritics 2');
    """)
    n_files = n_chunks = dropped = dropped_chunks = n_ocr = 0
    embed_texts = []
    for fid, pages in texts.items():
        sid, subject, course, title, kind = files[fid]
        rows = []
        for i, page in enumerate(pages, 1):
            page = re.sub(r"lOMoARcPSD\|\d+", " ", page)  # Studocu download watermark
            if len(page) < MIN_PAGE:
                continue
            is_ocr = i in ocr_pages.get(fid, ())
            if not readable(page, vocab, is_ocr):
                dropped += 1
                continue
            for c in chunks_of(page):
                q = quality(c, vocab)
                if is_ocr and q < MIN_QUALITY_OCR:
                    dropped_chunks += 1
                    continue
                rows.append((i, c, int(is_ocr), q))
        if not rows:
            continue
        db.execute("INSERT INTO files VALUES (?,?,?,?,?,?)", (fid, sid, subject, course, title, kind))
        label = f"{title} {subject}"
        for page, text, is_ocr, q in rows:
            cur = db.execute("INSERT INTO chunks(file_id, page, text, ocr, quality) VALUES (?,?,?,?,?)",
                             (fid, page, zlib.compress(text.encode("utf8"), 9), is_ocr, q))
            assert cur.lastrowid == len(embed_texts) + 1  # row i of the vector matrix is chunk id i + 1
            embed_texts.append(f"{subject}: {text}")
            db.execute("INSERT INTO chunks_fts(rowid, body, label) VALUES (?,?,?)", (cur.lastrowid, text, label))
            n_chunks += 1
            n_ocr += is_ocr
        n_files += 1
    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
    write_embeddings(db, embed_texts)
    db.commit()
    db.execute("VACUUM")
    db.close()
    print(f"indexed files {n_files} of {len(files)}, passages {n_chunks} ({n_ocr} from scanned pages), noisy pages dropped {dropped}, "
          f"noisy OCR passages dropped {dropped_chunks}, "
          f"index {os.path.getsize(OUT) / 1e6:.1f} MB -> {os.path.relpath(OUT, SITE)}")


if __name__ == "__main__":
    main()
