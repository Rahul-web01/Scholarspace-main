"""Query parsing, sentence picking, ranking rules and cited answers in api/search.py."""
import search


# ---------- query parsing ----------

def test_terms_drop_stopwords_and_duplicates():
    assert search.terms_of("What is the difference between TCP and TCP/IP?") == ["tcp", "ip"]


def test_terms_keep_at_most_16():
    assert len(search.terms_of(" ".join(f"word{i}" for i in range(30)))) == 16


def test_terms_ignore_single_letters():
    assert search.terms_of("a b c deadlock") == ["deadlock"]


def test_stem_removes_suffixes_but_keeps_short_words():
    assert search.stem("normalization") == "normal"
    assert search.stem("scheduling") == "schedul"
    assert search.stem("bus") == "bus"  # too short to stem


# ---------- sentences and key points ----------

def test_sentences_split_on_full_stops_bullets_and_lines():
    text = "Paging is a scheme. Segmentation differs.\n• Bullet one • Bullet two"
    assert search.sentences(text) == ["Paging is a scheme.", "Segmentation differs.", "Bullet one", "Bullet two"]


def test_definitions_score_higher():
    stems = ["deadlock"]
    plain = search.sentence_score("Deadlock happens in operating systems often enough.", stems)
    definition = search.sentence_score("Deadlock is a state where processes wait forever.", stems)
    assert definition > plain


def test_readable_rejects_numbers_and_tables():
    assert search.readable("Normalization is the process of organising data to reduce redundancy in tables.")
    assert not search.readable("12 34 56 78 90 | 1.2 | 3.4 | 5.6 | 7.8")


def test_snippet_grows_around_best_sentence():
    sents = ["First sentence here.", "Second one.", "Best sentence.", "Fourth one.", "Fifth one."]
    text, lo, hi = search.snippet_around(sents, 2)
    assert "Best sentence." in text and lo == 0 and hi == 4


# ---------- ranking ----------

def test_rrf_rewards_agreement_between_rankings():
    fused = search.fuse([[(1, -9.0), (2, -5.0)], [(2, 0.9), (3, 0.8)]])
    assert max(fused, key=fused.get) == 2
    assert abs(fused[2] - (1 / 62 + 1 / 61)) < 1e-12


def test_rrf_weights():
    fused = search.fuse([[(1, -9.0)], [(2, 0.9)]], [1.0, 2.0])
    assert fused[2] == 2 * fused[1]


def test_at_most_two_passages_per_file(search_mod):
    out = search_mod.search("cpu scheduling round robin process")
    files = [r["fileId"] for r in out["results"]]
    assert files and max(files.count(f) for f in set(files)) <= 2


def test_syllabus_ranks_below_notes(search_mod):
    out = search_mod.search("round robin cpu scheduling dispatcher", mode="bm25")
    titles = [r["title"] for r in out["results"]]
    assert titles.index("OS Notes") < titles.index("OS Syllabus")


def test_noisy_ocr_ranks_below_clean_text(search_mod):
    out = search_mod.search("cpu scheduling round robin dispatcher preemptive", mode="bm25")
    titles = [r["title"] for r in out["results"]]
    assert titles.index("OS Notes") < titles.index("OS Handwritten")


def test_subject_filter(search_mod):
    out = search_mod.search("process", subject="dbms")
    assert {r["subjectId"] for r in out["results"]} == {"dbms"}


def test_meaning_search_finds_related_words(search_mod):
    # "dispatcher preemptive" never appears in the DBMS or economics passages, and the vector ranking alone
    # must still put the scheduling notes first
    out = search_mod.search("preemptive dispatcher", mode="vector")
    assert out["results"][0]["subjectId"] == "os"


def test_hybrid_returns_results_with_key_points(search_mod):
    out = search_mod.search("What is normalization in DBMS?")
    assert out["results"][0]["title"] == "DBMS Notes"
    assert out["keyPoints"] and out["keyPoints"][0]["n"] == 1


def test_keyword_search_still_works_without_the_encoder(search_mod):
    search_mod._encoder = False  # no onnxruntime or model on this machine
    out = search_mod.search("What is normalization in DBMS?")
    assert out["results"][0]["title"] == "DBMS Notes"


def test_subject_abbreviations_come_from_subject_ids(search_mod):
    words = search_mod.subject_words(search_mod.db())
    assert words["os"] == {"os"}          # id "os", name "Operating Systems"
    assert "econ" in words and "ml" not in words  # aliases only for subjects that exist


def test_subject_abbreviation_boosts_instead_of_matching(search_mod):
    con = search_mod.db()
    assert search_mod.split_subject_words(con, ["round", "robin", "os"]) == (["round", "robin"], {"os"})
    assert search_mod.split_subject_words(con, ["os"]) == (["os"], set())  # alone, it is still searched for
    res = search_mod.search("dispatcher in os", mode="bm25")
    assert res["terms"] == ["dispatcher"]
    assert all(r["subjectId"] == "os" for r in res["results"])


def test_no_terms_returns_empty():
    assert search.search("what is the") == {"terms": [], "keyPoints": [], "results": []}


# ---------- cited answers ----------

RESULTS = [{"n": 1, "title": "OS Notes", "page": 14, "subject": "OS", "_text": "CPU scheduling ..."},
           {"n": 2, "title": "OS Notes", "page": 15, "subject": "OS", "_text": "Round robin ..."}]


def test_clean_answer_drops_unknown_citations():
    assert search.clean_answer("Round robin is preemptive [2][9].", {1, 2}) == "Round robin is preemptive [2]."


def test_clean_answer_drops_lead_in_line():
    assert search.clean_answer("Here are 3-6 short sentences:\n\nPaging splits memory [1].", {1}) == "Paging splits memory [1]."


def test_clean_answer_rejects_uncited_or_not_in_notes():
    assert search.clean_answer("Round robin is preemptive.", {1, 2}) is None
    assert search.clean_answer("NOT_IN_NOTES", {1, 2}) is None
    assert search.clean_answer("Only fake citations [7].", {1, 2}) is None


def test_answer_falls_back_to_next_provider(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    calls = []

    def post(url, key, body, timeout):
        calls.append(url)
        if "groq" in url:
            raise TimeoutError("rate limited")
        return {"choices": [{"message": {"content": "CPU scheduling picks the next process [1]."}}]}

    out = search.generate_answer("what is cpu scheduling", RESULTS, post=post)
    assert out == {"text": "CPU scheduling picks the next process [1].", "by": "gemini"}
    assert len(calls) == 2


def test_answer_is_none_without_keys(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert search.generate_answer("q", RESULTS, post=lambda *a: 1 / 0) is None


def test_answer_is_none_when_every_provider_fails(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert search.generate_answer("q", RESULTS, post=lambda *a: (_ for _ in ()).throw(OSError("down"))) is None


def test_public_hides_internal_fields():
    assert "_text" not in search.public(dict(RESULTS[0]))
