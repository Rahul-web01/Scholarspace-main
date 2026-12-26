"""Shared test helpers: import paths and a tiny search index built in a temporary folder."""
import os
import sqlite3
import sys
import zlib

SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(SITE, "api"), os.path.join(SITE, "api", "_rag"), os.path.join(SITE, "tools"),
          os.path.join(SITE, "tools", "rag")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402

import embed  # noqa: E402

# A made-up encoder: related words share a direction, so meaning search has something to find without the model.
TOPICS = {
    "sched": ["cpu", "process", "scheduling", "round", "robin", "dispatcher", "preemptive"],
    "db": ["normalization", "database", "relation", "table", "dependency", "normal", "form"],
    "econ": ["monetary", "policy", "inflation", "bank", "repo", "rate", "money"],
}


class FakeEncoder:
    def __init__(self):
        import numpy as np
        self.np = np
        rng = np.random.default_rng(7)
        self.vecs = {}
        for topic, words in TOPICS.items():
            base = rng.normal(size=embed.DIM)
            for w in words:
                self.vecs[w] = base + rng.normal(scale=0.3, size=embed.DIM)
        self.calls = 0

    def _one(self, text):
        np = self.np
        v = sum((self.vecs[w] for w in embed.words(text) if w in self.vecs), np.zeros(embed.DIM))
        n = np.linalg.norm(v)
        return (v / n if n else v).astype(np.float32)

    def passages(self, texts):
        self.calls += len(texts)
        return self.np.stack([self._one(t) for t in texts])

    def query(self, text):
        return self._one(text)


# (file id, subject id, subject, title, kind, page, text, ocr, quality)
PASSAGES = [
    ("f-os", "os", "Operating Systems", "OS Notes", "notes", 14,
     "CPU scheduling is the process of choosing which process runs next. Round robin is a preemptive scheduling "
     "algorithm. The dispatcher gives control of the CPU to the chosen process.", 0, 0.95),
    ("f-os", "os", "Operating Systems", "OS Notes", "notes", 15,
     "Preemptive scheduling lets the dispatcher stop a running process. CPU scheduling decides the order of "
     "processes in the ready queue.", 0, 0.95),
    ("f-os", "os", "Operating Systems", "OS Notes", "notes", 16,
     "Scheduling criteria include CPU utilisation and waiting time for each process in round robin scheduling.",
     0, 0.95),
    ("f-os2", "os", "Operating Systems", "OS Handwritten", "notes", 3,
     "cpu scheduling round robin process dispatcher preemptive notes", 1, 0.5),
    ("f-db", "dbms", "DBMS", "DBMS Notes", "notes", 7,
     "Normalization is the process of organising a database to reduce redundancy. A relation is in third normal "
     "form when every dependency is on the key.", 0, 0.9),
    ("f-syl", "os", "Operating Systems", "OS Syllabus", "syllabus", 1,
     "Unit 2 topics: CPU scheduling, round robin, process scheduling, dispatcher, preemptive scheduling.", 0, 0.9),
    ("f-eco", "econ", "Economics", "Monetary Policy", "notes", 2,
     "Monetary policy is how the central bank controls money supply and inflation. The repo rate is the rate at "
     "which the bank lends money.", 0, 0.9),
]


def build_index(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE files(id TEXT PRIMARY KEY, subject_id TEXT, subject TEXT, course TEXT, title TEXT, kind TEXT);
        CREATE TABLE chunks(id INTEGER PRIMARY KEY, file_id TEXT, page INTEGER, text BLOB, ocr INTEGER, quality REAL);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE VIRTUAL TABLE chunks_fts USING fts5(body, label, content='', tokenize='porter unicode61 remove_diacritics 2');
        CREATE TABLE embeddings(name TEXT PRIMARY KEY, data BLOB);
    """)
    seen, texts = set(), []
    for fid, sid, subj, title, kind, page, text, ocr, q in PASSAGES:
        if fid not in seen:
            seen.add(fid)
            db.execute("INSERT INTO files VALUES (?,?,?,?,?,?)", (fid, sid, subj, "B.Tech", title, kind))
        cur = db.execute("INSERT INTO chunks(file_id, page, text, ocr, quality) VALUES (?,?,?,?,?)",
                         (fid, page, zlib.compress(text.encode()), ocr, q))
        db.execute("INSERT INTO chunks_fts(rowid, body, label) VALUES (?,?,?)", (cur.lastrowid, text, title + " " + subj))
        texts.append(f"{subj}: {text}")
    q, scales = embed.quantize_matrix(FakeEncoder().passages(texts))
    db.execute("INSERT INTO embeddings VALUES ('vectors', ?)", (q.tobytes(),))
    db.execute("INSERT INTO embeddings VALUES ('scales', ?)", (scales.tobytes(),))
    db.commit()
    db.close()


@pytest.fixture(scope="session")
def index_path(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("rag") / "index.db")
    build_index(path)
    return path


@pytest.fixture()
def search_mod(index_path):
    import search
    search.open_db(index_path)
    search._encoder = FakeEncoder()
    search._subject_words = None
    yield search
    search._db = None
    search._encoder = None
    search._subject_words = None
