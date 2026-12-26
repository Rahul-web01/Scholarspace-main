"""ScholarSpace "Ask Notes": search inside the notes, with an optional cited answer. Standard library + numpy.

GET /api/search?q=<question>&subject=<optional subject id>[&answer=1][&mode=hybrid|bm25|vector]
-> {"terms": [...], "keyPoints": [{"text", "n"}], "results": [{"n", "title", "subject", "subjectId", "course",
    "page", "url", "snippet", "scanned"}], "answer": {"text", "by"} | null}

The index (api/_rag/index.db) is built every night by tools/rag/build_index.py and published as a GitHub release
asset; Vercel downloads it at build time (tools/fetch_index.py), and this function downloads it itself if missing.
1. Keyword search: SQLite FTS5 with BM25 ranking.
2. Meaning search: the question is embedded with bge-small-en-v1.5 (api/_rag/embed.py, onnxruntime on the CPU)
   and compared with every passage's embedding, so a question in other words still finds the right notes.
3. The two rankings are merged with reciprocal rank fusion (vector ranking weighted VECTOR_WEIGHT = 2, chosen with
   tools/rag/evaluate.py); syllabus pages, papers and noisy OCR passages are weighted lower, and each file gives at
   most two passages. Without numpy/onnxruntime or the model, search quietly falls back to keywords only.
4. In each passage, the sentences that match best become the "key points" (the extractive answer).
5. With answer=1 the top five passages go to a free LLM (Groq, then Gemini) for a short answer that cites them as
   [1]..[5]. If no key is set, the call fails or the answer cites nothing, "answer" is null and the page keeps
   showing the key points, so the feature never breaks.
"""
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "_rag"))
import embed  # noqa: E402

BUNDLED_DB = os.path.join(HERE, "_rag", "index.db")
DOWNLOADED_DB = "/tmp/scholarspace-index.db"
BUNDLED_MODEL = os.path.join(HERE, "_rag", "model")
DOWNLOADED_MODEL = "/tmp/scholarspace-model"
INDEX_URL = os.environ.get("INDEX_URL",
                           "https://github.com/Rahul-web01/Scholarspace-main/releases/download/search-index/index.db")
MAX_QUERY = 300
MAX_RESULTS = 6
SNIPPET = 480       # characters
CANDIDATES = 300    # passages taken from each ranking before fusion
RRF_K = 60          # reciprocal rank fusion constant
VECTOR_WEIGHT = float(os.environ.get("VECTOR_WEIGHT", "2.0"))  # weight of the meaning ranking against BM25
MIN_COSINE = 0.3    # meaning-search matches below this similarity are ignored

STOP = set("""a an the is are was were be been being of in on at to for and or not no what which who whom how why
when where explain define definition describe discuss write short note notes about with by from as it its this that
these those give list difference differentiate between do does did can could should would will shall i me my we you
your please tell detail details brief briefly mean meaning example examples also more than then there their them
they he she his her us our any all some into over under using use used""".split())
SUFFIXES = ("ization", "ations", "ation", "ments", "ment", "ness", "ities", "ity", "ings", "ing", "ies", "ed", "es", "s")

_lock = threading.Lock()
_db = None
_fts = None
_memory = None   # fallback when the runtime's SQLite has no FTS5: [(id, lowercase text)]
_vectors = None  # (numpy int8 matrix, float32 scales) or False when numpy / vectors are unavailable
_encoder = None  # embed.Encoder, or False when onnxruntime / the model is unavailable


def stem(word):
    for suf in SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def terms_of(text):
    return [t for t in dict.fromkeys(re.findall(r"[a-z0-9]+", text.lower())) if t not in STOP and len(t) > 1][:16]


def db_path():
    if os.path.exists(BUNDLED_DB):
        return BUNDLED_DB
    if not os.path.exists(DOWNLOADED_DB):  # not bundled at build time: fetch the latest published index once
        tmp = DOWNLOADED_DB + ".%d" % os.getpid()
        with urllib.request.urlopen(INDEX_URL, timeout=8) as r, open(tmp, "wb") as f:
            while True:
                block = r.read(1 << 20)
                if not block:
                    break
                f.write(block)
        os.replace(tmp, DOWNLOADED_DB)
    return DOWNLOADED_DB


def open_db(path):
    global _db, _fts, _memory, _vectors
    with _lock:
        _db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
        try:
            _db.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'test' LIMIT 1").fetchall()
            _fts = True
        except sqlite3.OperationalError:
            _fts = False
        _memory = _vectors = None
        return _db


def db():
    return _db if _db is not None else open_db(db_path())


def lexical(con, terms):
    """[(chunk id, bm25 score)] best (most negative) first. FTS5 BM25, else a simple in-memory TF-IDF scan."""
    global _memory
    if _fts:
        match = " OR ".join('"%s"' % t for t in terms)
        return con.execute("SELECT rowid, bm25(chunks_fts, 1.0, 0.75) FROM chunks_fts WHERE chunks_fts MATCH ? "
                           "ORDER BY bm25(chunks_fts, 1.0, 0.75) LIMIT ?", (match, CANDIDATES)).fetchall()
    with _lock:
        if _memory is None:
            _memory = [(cid, zlib.decompress(t).decode("utf8").lower())
                       for cid, t in con.execute("SELECT id, text FROM chunks")]
    stems = [stem(t) for t in terms]
    df = [sum(1 for _, t in _memory if s in t) or 1 for s in stems]
    n = len(_memory)
    scored = []
    for cid, text in _memory:
        score = -sum(math.log(1 + text.count(s)) * math.log(n / d) for s, d in zip(stems, df))
        if score < 0:
            scored.append((cid, score))
    scored.sort(key=lambda r: r[1])
    return scored[:CANDIDATES]


def vectors(con):
    global _vectors
    with _lock:
        if _vectors is None:
            try:
                import numpy as np
                data = dict(con.execute("SELECT name, data FROM embeddings"))
                mat = np.frombuffer(data["vectors"], dtype=np.int8).reshape(-1, embed.DIM)
                _vectors = (mat, np.frombuffer(data["scales"], dtype=np.float32))
            except (ImportError, sqlite3.OperationalError, KeyError):
                _vectors = False  # older index or no numpy: keyword search only
        return _vectors


def encoder():
    """The question encoder, loaded once; False if it cannot run here (search then uses keywords only)."""
    global _encoder
    with _lock:
        if _encoder is None:
            try:
                model = BUNDLED_MODEL if embed.has_model(BUNDLED_MODEL) else embed.download_model(DOWNLOADED_MODEL, 8)
                _encoder = embed.Encoder(model, threads=2)
            except Exception as e:  # no onnxruntime, no network for the model, ...
                print(json.dumps({"event": "no_meaning_search", "error": repr(e)[:200]}))
                _encoder = False
        return _encoder


def semantic(con, query):
    """[(chunk id, cosine similarity)] best first, or [] when meaning search is unavailable."""
    vec = vectors(con)
    if not vec:
        return []
    import numpy as np
    enc = encoder()
    if not enc:
        return []
    q = enc.query(query)
    mat, scales = vec
    sims = (mat.astype(np.float32) @ np.asarray(q, dtype=np.float32)) * scales
    k = min(CANDIDATES, len(sims))
    top = np.argpartition(-sims, k - 1)[:k]
    top = top[np.argsort(-sims[top])]
    return [(int(i) + 1, float(sims[i])) for i in top if sims[i] >= MIN_COSINE]


def fuse(rankings, weights=None, k=RRF_K):
    """Weighted reciprocal rank fusion: {chunk id: sum over rankings of weight / (k + rank)}."""
    fused = {}
    for ranking, w in zip(rankings, weights or [1.0] * len(rankings)):
        for rank, (cid, _) in enumerate(ranking, 1):
            fused[cid] = fused.get(cid, 0.0) + w / (k + rank)
    return fused


def rank(query, con, terms, mode="hybrid"):
    """{chunk id: fused score} before weights, subject filtering and the two-per-file limit."""
    lex = lexical(con, terms) if mode in ("hybrid", "bm25") and terms else []
    sem = semantic(con, query) if mode in ("hybrid", "vector") else []
    return fuse([lex, sem], [1.0, VECTOR_WEIGHT if mode == "hybrid" else 1.0])


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9•\-(])|\s*[•]\s*|\n+", text) if s.strip()]


def sentence_score(sent, stems):
    low = sent.lower()
    words = set(re.findall(r"[a-z0-9]+", low))
    hits = sum(1 for s in stems if any(w.startswith(s) for w in words))
    if hits and re.search(r"\b(is|are|refers to|means|defined as|known as)\b", low):
        hits += 0.5  # definitions make good answers
    if len(sent) < 30 or len(sent) > 400:
        hits *= 0.6
    return hits


def readable(sent):
    """A key point should be prose, not a table row, code or a list of numbers."""
    letters = sum(c.isalpha() for c in sent)
    return letters / len(sent) >= 0.7 and len(re.findall(r"[A-Za-z]{3,}", sent)) >= 6


def snippet_around(sents, best):
    """The best sentence plus its neighbours, up to SNIPPET characters. -> (text, first index, last index)"""
    lo = hi = best
    snippet = sents[best] if sents else ""
    while len(snippet) < SNIPPET:
        grew = False
        if hi < len(sents) - 1:
            hi += 1
            grew = True
        if lo > 0 and len(" ".join(sents[lo - 1:hi + 1])) <= SNIPPET:
            lo -= 1
            grew = True
        snippet = " ".join(sents[lo:hi + 1])
        if not grew:
            break
    if len(snippet) > SNIPPET + 120:
        snippet = snippet[: SNIPPET + 120].rsplit(" ", 1)[0] + " …"
    return snippet, lo, hi


# Words people use for a subject ("dbms", "os", "ml"). In "normalization in dbms" the abbreviation is all over every
# DBMS passage, so as a keyword it outranks "normalization". It chooses the subject instead: it is left out of the
# keyword match and that subject's passages get SUBJECT_BOOST. Abbreviations come from subject ids (itm-dbms).
SUBJECT_BOOST = 1.5
ALIASES = {"ml": "machine-learning", "ai": "artificial-intelligence", "cn": "computer-networks",
           "dsa": "data-structures", "toc": "automata", "cd": "compiler-design", "se": "software-engineering"}
NOT_ABBREVIATIONS = {"itm", "bba", "maths", "chemistry", "engine", "system", "startup"}
_subject_words = None


def subject_words(con):
    """{word: {subject ids}} for abbreviations that name a subject."""
    global _subject_words
    with _lock:
        if _subject_words is None:
            words = {}
            for sid, name in con.execute("SELECT DISTINCT subject_id, subject FROM files"):
                name_words = set(re.findall(r"[a-z]+", (name or "").lower()))
                for t in (sid or "").split("-"):
                    if 2 <= len(t) <= 5 and t.isalpha() and t not in name_words and t not in NOT_ABBREVIATIONS:
                        words.setdefault(t, set()).add(sid)
                for alias, suffix in ALIASES.items():
                    if sid and (sid == suffix or sid.endswith("-" + suffix)):
                        words.setdefault(alias, set()).add(sid)
            _subject_words = words
        return _subject_words


def split_subject_words(con, terms):
    """(keyword terms, subject ids to boost): subject abbreviations move out of the terms, unless nothing is left."""
    known = subject_words(con)
    named = [t for t in terms if t.lower() in known]
    rest = [t for t in terms if t.lower() not in known]
    if not named or not rest:
        return terms, set()
    return rest, set().union(*(known[t.lower()] for t in named))


def weighted(fused, meta, quality, query, subject=None, boost=frozenset()):
    """[(score, chunk id)] best first: syllabus and papers lower, noisy OCR lower, optional subject filter."""
    wants_papers = bool(re.search(r"\b(question|paper|pyq|exam|important)\b", query.lower()))
    weight = {"syllabus": 0.45, "papers": 1.0 if wants_papers else 0.8}
    return sorted(((score * weight.get(meta[cid][7], 1.0) * (0.6 + 0.4 * (quality.get(cid) or 1.0))
                    * (SUBJECT_BOOST if meta[cid][3] in boost else 1.0), cid)
                   for cid, score in fused.items() if cid in meta and (not subject or meta[cid][3] == subject)),
                  key=lambda r: -r[0])


def search(query, subject=None, mode="hybrid", con=None):
    terms = terms_of(query)
    if not terms:
        return {"terms": [], "keyPoints": [], "results": []}
    con = con or db()
    terms, boost = split_subject_words(con, terms)
    if subject:
        boost = set()  # a chosen subject already filters
    fused = rank(query, con, terms, mode)
    if not fused:
        return {"terms": [stem(t) for t in terms], "keyPoints": [], "results": []}
    ids = list(fused)
    meta, quality = {}, {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for cid, fid, page, text, sid, subj, course, title, kind, ocr, q in con.execute(
                "SELECT c.id, c.file_id, c.page, c.text, f.subject_id, f.subject, f.course, f.title, f.kind, c.ocr, "
                "c.quality FROM chunks c JOIN files f ON f.id = c.file_id WHERE c.id IN (%s)" % ",".join("?" * len(part)),
                part):
            meta[cid] = (fid, page, text, sid, subj, course, title, kind, ocr)
            quality[cid] = q
    ranked = weighted(fused, meta, quality, query, subject, boost)

    stems = [stem(t) for t in terms]
    results, per_file, points = [], {}, []
    for _, cid in ranked:
        fid, page, blob, sid, subj, course, title, kind, ocr = meta[cid]
        if per_file.get(fid, 0) >= 2:
            continue
        per_file[fid] = per_file.get(fid, 0) + 1
        n = len(results) + 1
        text = zlib.decompress(blob).decode("utf8")
        sents = sentences(text)
        scores = [sentence_score(s, stems) for s in sents]
        best = max(range(len(sents)), key=lambda i: scores[i]) if sents else 0
        snippet, lo, hi = snippet_around(sents, best)
        results.append({"n": n, "title": title, "subject": subj, "subjectId": sid, "course": course, "page": page,
                         "url": "https://drive.google.com/file/d/%s/view" % fid, "scanned": bool(ocr), "fileId": fid,
                         "snippet": ("… " if lo > 0 else "") + snippet + (" …" if hi < len(sents) - 1 else ""),
                         "_text": text})
        need = max(1, math.ceil(len(stems) * 0.6))
        for s, sc in zip(sents, scores):
            if kind != "syllabus" and sc >= max(1, need - 0.5) and 30 <= len(s) <= 400 and readable(s):
                points.append((bool(ocr), -sc, n, s))  # typed text first: OCR sentences only fill the gaps
        if len(results) >= MAX_RESULTS:
            break

    # key points must contain the question's most specific word (the one found in the fewest passages)
    texts = [" ".join(sentences(r["snippet"])).lower() for r in results]
    found = {st: sum(1 for t in texts if st in t) for st in stems}
    specific = min((st for st in stems if found[st]), key=lambda st: found[st], default=None)
    key_points, seen = [], set()
    for _, _, n, s in sorted(points)[:30]:
        if specific and len(stems) > 1 and specific not in s.lower():
            continue
        sig = re.sub(r"[^a-z0-9]", "", s.lower())[:80]
        if sig in seen:
            continue
        seen.add(sig)
        key_points.append({"text": s, "n": n})
        if len(key_points) >= 4:
            break
    return {"terms": stems, "keyPoints": key_points, "results": results}


# ---------- cited answers (optional, free LLM tiers) ----------

def providers():
    """OpenAI-compatible chat endpoints to try in order; each needs its key in the environment."""
    out = []
    if os.environ.get("GROQ_API_KEY"):
        out.append(("groq", "https://api.groq.com/openai/v1/chat/completions", os.environ["GROQ_API_KEY"],
                    os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")))
    if os.environ.get("GEMINI_API_KEY"):
        out.append(("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    os.environ["GEMINI_API_KEY"], os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")))
    if os.environ.get("LOCAL_LLM_URL"):  # for local development, e.g. Ollama: http://localhost:11434/v1
        out.append(("local", os.environ["LOCAL_LLM_URL"].rstrip("/") + "/chat/completions", "local",
                    os.environ.get("LOCAL_LLM_MODEL", "llama3.2")))
    return out


def answer_prompt(query, results):
    sources = "\n\n".join("[%d] %s, page %s (%s)\n%s" % (r["n"], r["title"], r["page"], r["subject"], r["_text"][:1400])
                          for r in results)
    return [
        {"role": "system", "content":
            "You help university students revise. Answer ONLY from the numbered passages from their notes. "
            "Write 3-6 short sentences or bullet points in simple English. After every fact add the number of the "
            "passage it came from in square brackets, like [2]. If the passages do not answer the question, reply "
            "exactly: NOT_IN_NOTES"},
        {"role": "user", "content": "Passages:\n\n" + sources + "\n\nQuestion: " + query},
    ]


def clean_answer(text, valid):
    """Keep an answer only if it cites at least one real passage; drop citations to passages that do not exist."""
    text = (text or "").strip()
    if not text or "NOT_IN_NOTES" in text:
        return None
    # small models like to open with "Here are 3-6 short sentences:" - drop such a lead-in line
    text = re.sub(r"^(here (is|are)|sure|okay|certainly)\b[^\n]*:\s*\n+", "", text, flags=re.I).strip()
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", text)}
    if not cited & valid:
        return None
    text = re.sub(r"\[(\d+)\]", lambda m: m.group(0) if int(m.group(1)) in valid else "", text)
    return text[:2000]


def generate_answer(query, results, deadline=None, post=None):
    """{"text", "by"} or None. post(url, key, body, timeout) -> response dict (replaceable in tests)."""
    top = results[:5]
    if not top:
        return None
    post = post or _post_json
    deadline = deadline or float(os.environ.get("ANSWER_DEADLINE", "6.5"))  # Vercel stops the function at 10 s
    started = time.time()
    for name, url, key, model in providers():
        left = deadline - (time.time() - started)
        if left < 1:
            break
        try:
            reply = post(url, key, {"model": model, "messages": answer_prompt(query, top), "temperature": 0.2,
                                    "max_tokens": 400}, left)
            text = clean_answer(reply["choices"][0]["message"]["content"], {r["n"] for r in top})
            if text:
                return {"text": text, "by": name}
        except Exception as e:  # rate limit, timeout, bad key: try the next provider, then fall back
            print(json.dumps({"event": "answer_failed", "provider": name, "error": repr(e)[:200]}))
    return None


def _post_json(url, key, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode("utf8"), {
        "Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def public(result):
    return {k: v for k, v in result.items() if not k.startswith("_")}


class handler(BaseHTTPRequestHandler):
    def _send(self, status, body, cache=False):
        data = json.dumps(body, ensure_ascii=False).encode("utf8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        # identical searches are served from Vercel's cache for a day
        self.send_header("Cache-Control", "public, s-maxage=86400, max-age=300" if cache else "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            qs = parse_qs(urlparse(self.path).query)
            query = re.sub(r"\s+", " ", (qs.get("q") or [""])[0]).strip()[:MAX_QUERY]
            subject = (qs.get("subject") or [""])[0]
            if not re.fullmatch(r"[a-z0-9-]{2,60}", subject or ""):
                subject = None
            mode = (qs.get("mode") or ["hybrid"])[0]
            if mode not in ("hybrid", "bm25", "vector"):
                mode = "hybrid"
            if len(query) < 2:
                return self._send(400, {"error": "Please type a question or topic."})
            started = time.time()
            out = search(query, subject, mode)
            wants_answer = (qs.get("answer") or [""])[0] == "1"
            out["answer"] = generate_answer(query, out["results"]) if wants_answer else None
            # one line per search in the Vercel logs: what students look for and what finds nothing
            print(json.dumps({"event": "search", "q": query, "subject": subject, "results": len(out["results"]),
                              "answered": bool(out["answer"]), "ms": int((time.time() - started) * 1000)}))
            out["results"] = [public(r) for r in out["results"]]
            # an answer that failed (rate limit, timeout) must not be cached for a day: the next visitor retries
            self._send(200, out, cache=not (wants_answer and out["results"] and not out["answer"]))
        except Exception as e:  # never show internals to visitors
            print("search failed:", repr(e))
            self._send(500, {"error": "Search isn't working right now. Please try again."})
