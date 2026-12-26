"""Embeddings, index building, catalog building, subject suggestions, link checking and evaluation."""
import io
import urllib.error

import pytest

import build_catalog as bc
import build_index
import check_links
import embed
import evaluate
import suggest_subjects as ss

# ---------- embed.py ----------

VOCAB = {"[UNK]": 0, "[CLS]": 101, "[SEP]": 102, "dead": 1, "##lock": 2, "cpu": 3, "-": 4, "scheduling": 5,
         "!": 6, "cafe": 7, ",": 8}


def test_wordpiece_splits_into_known_pieces():
    assert embed.tokenize("Deadlock, CPU-scheduling!", VOCAB) == ["dead", "##lock", ",", "cpu", "-", "scheduling", "!"]


def test_unknown_word_becomes_unk():
    assert embed.tokenize("xyzzy cpu", VOCAB) == ["[UNK]", "cpu"]


def test_input_ids_add_cls_and_sep_within_limit():
    assert embed.input_ids("cpu cpu cpu cpu", VOCAB, 4) == [101, 3, 3, 102]


def test_normalize_lowercases_strips_accents_and_private_use_glyphs():
    assert embed.normalize("Café\uf0b7") == "cafe"


def test_token_limit():
    assert len(embed.tokenize("cpu " * 1000, VOCAB)) == embed.PASSAGE_TOKENS


def test_quantize_round_trip():
    vec = [((i * 37) % 23 - 11) / 11 for i in range(embed.DIM)]
    back = embed.dequantize(embed.quantize(vec))
    assert max(abs(a - b) for a, b in zip(vec, back)) < 0.01


def test_quantize_matrix_keeps_direction():
    import numpy as np
    mat = np.random.default_rng(1).normal(size=(5, embed.DIM)).astype(np.float32)
    mat /= np.linalg.norm(mat, axis=1, keepdims=True)
    q, scales = embed.quantize_matrix(mat)
    back = q.astype(np.float32) * scales[:, None]
    assert q.dtype == np.int8 and (np.sum(back * mat, axis=1) > 0.999).all()


# ---------- build_index.py ----------

def test_chunks_are_near_target_size():
    page = " ".join(f"Sentence number {i} explains one idea." for i in range(200))
    parts = build_index.chunks_of(page)
    assert len(parts) > 3
    assert all(build_index.CHUNK * 0.4 <= len(p) <= build_index.CHUNK * 1.3 for p in parts[:-1])
    assert "".join(parts).replace(" ", "") == page.replace(" ", "")


def test_short_tail_joins_previous_chunk():
    page = "A" * 900 + ". " + "Tail."
    assert len(build_index.chunks_of(page)) == 1


def test_quality_scores_real_words_higher():
    vocab = {"process", "scheduling", "cpu", "the", "runs", "next"}
    assert build_index.quality("the cpu scheduling process runs next", vocab) == 1.0
    assert build_index.quality("xqz wlrp the gggk tthn", vocab) < 0.4
    assert build_index.quality("", vocab) == 0.0


def test_embeddings_are_cached_by_text(tmp_path):
    from conftest import FakeEncoder
    enc = FakeEncoder()
    first = build_index.embed_all(["OS: cpu scheduling", "DB: normalization"], str(tmp_path), enc)
    assert enc.calls == 2 and first.shape == (2, embed.DIM)
    again = build_index.embed_all(["DB: normalization", "OS: cpu scheduling", "Econ: inflation"], str(tmp_path), enc)
    assert enc.calls == 3  # only the new passage was embedded
    assert abs(float(again[0] @ first[1]) - 1) < 1e-3  # float16 cache keeps the vector


def test_readable_is_more_lenient_for_ocr():
    vocab = {f"word{i}" for i in range(10)} | {"real", "text", "here"}
    page = "real text here real text qqq www eee rrr"
    assert build_index.readable(page, vocab, ocr=True)
    assert not build_index.readable(page, vocab, ocr=False)


# ---------- build_catalog.py ----------

def subject(id, src):
    return bc.S(id, id.title(), "btech-cse", src)


def test_single_file_beats_folder():
    files = {"OS/a.pdf": "A", "OS/b.pdf": "B"}
    owner, problems = bc.assign([subject("os", ["OS"]), subject("dbms", ["OS/b.pdf"])], files, {"OS": "F"})
    assert owner == {"OS/a.pdf": "os", "OS/b.pdf": "dbms"} and problems == []


def test_file_ids_resolve_to_current_path():
    owner, problems = bc.assign([subject("os", ["id:B"])], {"Renamed/b.pdf": "B"}, {})
    assert owner == {"Renamed/b.pdf": "os"} and problems == []


def test_problems_are_reported():
    subjects = [subject("os", ["gone.pdf", "id:XYZ", "NoFolder"]), subject("dbms", ["x.pdf"]), subject("cn", ["x.pdf"])]
    _, problems = bc.assign(subjects, {"x.pdf": "X"}, {})
    assert any("file not on Drive: gone.pdf" in p for p in problems)
    assert any("file ID not on Drive: id:XYZ" in p for p in problems)
    assert any("folder not on Drive: NoFolder" in p for p in problems)
    assert any("file already in dbms" in p for p in problems)


def test_subject_map_adds_confirmed_files(tmp_path):
    path = tmp_path / "subject-map.tsv"
    path.write_text("file_id\tsubject_id\nB\tos\nC\tmissing-subject\n")
    subjects = [subject("os", [])]
    bc.apply_subject_map(subjects, bc.load_subject_map(str(path)))
    owner, _ = bc.assign(subjects, {"Inbox/b.pdf": "B"}, {})
    assert owner == {"Inbox/b.pdf": "os"}


def test_clean_name():
    assert bc.clean_name("Folder/DOC-20240101-WA0003.Unit_1 notes (2).pdf") == "Unit 1 notes"


# ---------- suggest_subjects.py ----------

def test_suggests_subject_of_sibling_files_and_matching_name():
    subjects = [bc.S("os", "Operating Systems", "b", ["OS"]), bc.S("dbms", "Database Management", "b", ["DB"])]
    files = {"OS/u1.pdf": "1", "OS/u2.pdf": "2", "DB/u1.pdf": "3", "OS/new.pdf": "4", "Misc/database notes.pdf": "5"}
    owner = {"OS/u1.pdf": "os", "OS/u2.pdf": "os", "DB/u1.pdf": "dbms"}
    prof = ss.subject_profiles(subjects, owner, files)
    assert ss.suggest("OS/new.pdf", "4", subjects, owner, prof)[0][1] == "os"
    assert ss.suggest("Misc/database notes.pdf", "5", subjects, owner, prof)[0][1] == "dbms"


# ---------- check_links.py ----------

def test_site_files_lists_each_id_once():
    cat = {"subjects": [{"name": "OS", "files": [{"id": "A", "t": "x"}, {"id": "B", "t": "y"}]},
                        {"name": "CN", "files": [{"id": "A", "t": "x"}]}]}
    assert [f[0] for f in check_links.site_files(cat)] == ["A", "B"]


@pytest.mark.parametrize("code,location,expected", [(404, "", 404), (302, "https://accounts.google.com/x", 302)])
def test_status_reports_gone_and_private(monkeypatch, code, location, expected):
    def fake_open(req, timeout):
        raise urllib.error.HTTPError(req.full_url, code, "x", {"Location": location}, io.BytesIO())
    monkeypatch.setattr(check_links._opener, "open", fake_open)
    assert check_links.status("A", tries=1) == expected


def test_status_retries_when_throttled(monkeypatch):
    answers = iter([429])
    monkeypatch.setattr(check_links.time, "sleep", lambda s: None)

    class OK:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout):
        code = next(answers, None)
        if code:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO())
        return OK()
    monkeypatch.setattr(check_links._opener, "open", fake_open)
    assert check_links.status("A") == 200


# ---------- evaluate.py ----------

def test_metrics():
    questions = [{"q": "a", "file": "F1", "page": 5}, {"q": "b", "file": "F2", "page": 1}, {"q": "c", "file": "F3", "page": 1}]
    answers = {"a": [{"fileId": "F1", "page": 6}], "b": [{"fileId": "X", "page": 1}, {"fileId": "F2", "page": 9}],
               "c": [{"fileId": "X", "page": 1}]}
    s = evaluate.evaluate(questions, "hybrid", lambda q, mode: {"results": answers[q]})
    assert s["top5_file"] == pytest.approx(2 / 3)
    assert s["top5_page"] == pytest.approx(1 / 3)
    assert s["mrr"] == pytest.approx((1 + 0.5) / 3)
