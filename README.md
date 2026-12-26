<div align="center">

# ScholarSpace

**Free notes, previous year papers and practice sets for university students, with full-text search inside every file.**

### [Live demo → scholarspace-main.vercel.app](https://scholarspace-main.vercel.app)

![HTML5](https://img.shields.io/badge/HTML5-E34F26?style=for-the-badge&logo=html5&logoColor=white)
![CSS3](https://img.shields.io/badge/CSS3-1572B6?style=for-the-badge&logo=css3&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=for-the-badge&logo=javascript&logoColor=black)
![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite_FTS5-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Java](https://img.shields.io/badge/Java_21-ED8B00?style=for-the-badge&logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring_Boot-6DB33F?style=for-the-badge&logo=springboot&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL_+_pgvector-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)
![Vercel](https://img.shields.io/badge/Vercel-000000?style=for-the-badge&logo=vercel&logoColor=white)

[Report a bug](https://github.com/Rahul-web01/Scholarspace-main/issues) · [Request a feature](https://github.com/Rahul-web01/Scholarspace-main/issues)

</div>

---

## What it does

Study material at most colleges lives in scattered WhatsApp groups and private drives. ScholarSpace puts it in one
place, organised by college, course, year and subject, and lets students search *inside* the files, including scanned
and handwritten pages.

- **800+ files across 130+ subjects, with 13,800+ scanned and handwritten pages read by OCR**: notes, previous year question papers (PYQs), practice sets, books and syllabus PDFs.
- **B.Tech CSE, kept separate per college**, because syllabi and exams differ:
  - **BBD University**, matched to the 2026-27 syllabus.
  - **ITM College (AKTU)**, with AKTU-syllabus notes.
- **BBA (BBD University)**, matched to the 2023-24 NEP syllabus.
- **Other courses**: Mechanical, Electrical and Civil subjects, B.Pharm, Agriculture and official syllabus PDFs.

No sign-in, no ads, no paid APIs (the optional AI answers use free tiers).

## Features

| Feature | Details |
| :--- | :--- |
| **Ask Notes** | Search inside every note and paper: keyword (BM25) and meaning (embedding) rankings merged with reciprocal rank fusion. Shows the key sentences and the exact passages that match, with a link to the file and page. Can be limited to one subject. |
| **Cited answers** | A short answer written by a free LLM (Groq, then Gemini) from the top five passages, citing each fact as [1]..[5]. Answers that cite nothing are thrown away, and if the LLM is down or rate-limited the page shows the extractive key points instead, so search never breaks. |
| **Measured quality** | An evaluation set with the right file and page for each question; `evaluate.py` reports top-5 accuracy and MRR every night. See [Search quality](#search-quality). |
| **Scanned pages included** | Pages without a text layer are read with free, offline OCR (RapidOCR / PaddleOCR models), so handwritten notes are searchable too. |
| **Instant subject search** | Search every subject and file from the home page; press <kbd>/</kbd> to focus, arrow keys and <kbd>Enter</kbd> to pick. |
| **College and year browsing** | Pick a college and year to see only the subjects you study. |
| **Files grouped by type** | Each subject page splits Notes, PYQs, Practice and Books, with a filter box. |
| **View or download** | Files open in Google Drive's viewer or download in one click. |
| **SGPA calculator** | Add subjects, credits and marks; SGPA and grades update live on the 10-point scale. |
| **Light and dark mode** | Follows the system theme, with a toggle that is remembered. |
| **Self-updating** | A nightly GitHub Actions job picks up new Drive files, reads them and rebuilds the search index (published as a release asset, not committed). |
| **Automatic subject mapping** | New Drive files are matched to a subject from their folder, file name and first pages (88% right on the first guess); one click on an admin page confirms it. |
| **Broken-link checks** | A weekly job opens Drive links for every file and keeps one GitHub issue listing any that stopped working. |
| **Java search API** | The same search as a Spring Boot service on Postgres full-text search + pgvector, with no 10-second limit and no database file. |

## How it works

The site is plain HTML, CSS and JavaScript with no build step. All study files live in public Google Drive folders.
Two offline pipelines turn those folders into a static catalog and a search index, and one small Python function
answers searches.

```mermaid
flowchart LR
    D[(Public Google Drive folders)] --> C[crawl_drive.py<br/>list files and folders]
    C --> B[build_catalog.py<br/>map files to subjects]
    B --> J[assets/js/catalog.js]
    J --> S[Static site<br/>browse and subject pages]

    D --> E[extract_text.py<br/>PDF, DOCX, PPTX text per page]
    E --> O[ocr_pages.py<br/>OCR for scanned pages]
    O --> I[build_index.py<br/>passages, FTS5 index,<br/>bge-small embeddings]
    I --> R[(index.db as a<br/>GitHub release asset)]
    R --> A[api/search.py on Vercel<br/>BM25 + vectors, RRF]
    I --> PG[(Postgres + pgvector)]
    PG --> JA[search-api<br/>Spring Boot]
    A --> K[ask.html]
    JA --> K
    A --> L[Groq / Gemini<br/>cited answer]
```

### The search pipeline

**1. Extract.** [`tools/rag/extract_text.py`](site/tools/rag/extract_text.py) reads every published
PDF (with `pdftotext`), Word and PowerPoint file page by page, plus approved student uploads.
[`tools/rag/ocr_pages.py`](site/tools/rag/ocr_pages.py) renders pages that have no text and reads them
with RapidOCR (`--gpu` for an NVIDIA card). It can be stopped and resumed at any time. All extracted text is stored
gzip-compressed in `tools/rag/text/` by [`text_store.py`](site/tools/rag/text_store.py), so no file is
read twice.

**2. Index.** [`tools/rag/build_index.py`](site/tools/rag/build_index.py) drops cover pages and pages
that are mostly OCR noise (checked against an English word list plus words that recur across files), splits the rest
into ~1,000-character passages at sentence boundaries, gives each passage a **quality score** (share of real words;
noisy OCR passages below 0.4 are dropped) and writes them to SQLite:

- `files`: one row per file (subject, course, title, kind)
- `chunks`: zlib-compressed passage text, page number, OCR flag and quality score
- `chunks_fts`: an **FTS5** virtual table over passage text and file/subject names, using the `porter unicode61` tokenizer
- `embeddings`: a 384-number **bge-small-en-v1.5** vector per passage, stored as int8 (the int8-quantized ONNX model runs on the CPU).
  Vectors of unchanged passages are cached, so a nightly run only embeds new ones.

The index (about 47 MB) is **not committed**: the nightly job uploads it as the `search-index` release asset, and
Vercel downloads it at build time ([`tools/fetch_index.py`](site/tools/fetch_index.py)).

**3. Rank.** [`api/search.py`](site/api/search.py) is a Vercel Python function. For each query it:

1. removes stop words and keeps up to 16 terms;
2. ranks passages by keywords with FTS5 **BM25** (`bm25(chunks_fts, 1.0, 0.75)`, so passage text counts more than
   file names);
3. ranks passages by meaning: the question is embedded with the same model (with bge's search instruction) and
   compared with every passage vector (one numpy matrix product over 37,000 rows);
4. merges both rankings with **reciprocal rank fusion** (meaning weighted 2:1, chosen with the evaluation set);
5. down-weights syllabus pages, question papers unless the query asks for them, and passages with low OCR quality;
6. keeps at most two passages per file and six results in total;
7. scores each sentence by matched terms (with a bonus for definitions) to build a snippet and up to four
   "key points", preferring typed text over OCR text;
8. on request, sends the top five passages to a free LLM for a short answer that cites them as [1]..[5].

If numpy or onnxruntime is missing it falls back to keywords only, and if the runtime's SQLite lacks FTS5 it uses an
in-memory TF-IDF scan.

Identical searches are cached by Vercel for a day (a failed answer is never cached).

### Search quality

[`tools/rag/evaluate.py`](site/tools/rag/evaluate.py) runs two question sets through the real search and checks
whether the passage that answers each question comes back. The 50 questions were written by a local LLM from 50
random passages (38 subjects, 15 from scanned pages); the paraphrased set asks the same things in other words,
without the textbook terms.

| Questions | Search | Top-5 (right file) | Top-5 (right page ±1) | MRR |
| :--- | :--- | :---: | :---: | :---: |
| Original wording | Keywords (BM25), before | 94% | 82% | 0.77 |
| Original wording | **Hybrid (BM25 + bge-small, RRF)** | **100%** | **90%** | **0.82** |
| Paraphrased | Keywords (BM25), before | 68% | 34% | 0.47 |
| Paraphrased | **Hybrid** | **70%** | 34% | **0.53** |
| Paraphrased | Meaning only (bge-small) | 74% | 44% | 0.56 |

Hybrid search finds the right file for every original question and ranks it higher in both sets. Questions in
other words are still the hard case; 50 questions is a small set (one question is 2 points), so treat small
differences with care. The Java API (Postgres BM25 + pgvector, same model) scores the same on both sets:
100% / 88% / 0.82 and 70% / 36% / 0.54. A first try with a static word-embedding model (potion-base-8M) made results *worse* than
BM25 alone, which is why the evaluation set came first.

### Automatic updates

[`.github/workflows/update-notes.yml`](.github/workflows/update-notes.yml) runs every night at 02:00 IST and on demand
(**Actions → Update notes and search → Run workflow**). It re-crawls both Drive folders, rebuilds the catalog, extracts
and OCRs anything new, rebuilds the index, runs the evaluation, uploads the index to the `search-index` release,
copies it to Postgres (if `DATABASE_URL` is set) and pushes the small text changes, which triggers a Vercel
redeploy. Files that no subject owns yet are listed in the run summary with a guessed subject.

## Tech stack

| Layer | Technology |
| :--- | :--- |
| Frontend | HTML, CSS, vanilla JavaScript (no framework, no build step) |
| Search API | Python 3, SQLite FTS5 (BM25), numpy + onnxruntime (bge-small-en-v1.5 embeddings), reciprocal rank fusion |
| Java search API | Java 21, Spring Boot 4, JDBC, Flyway, PostgreSQL full-text search + pgvector, onnxruntime |
| Answers | Groq / Gemini free tiers (OpenAI-compatible API), extractive fallback |
| Tests | pytest, JUnit 5 + Testcontainers (pgvector), GitHub Actions on every push |
| Text extraction | `pdftotext` (poppler-utils), Python `zipfile` for DOCX/PPTX |
| OCR | RapidOCR with ONNX Runtime (CPU or NVIDIA GPU) |
| Storage | Google Drive (files), SQLite (search index, as a release asset), Postgres (Java API) |
| Automation | GitHub Actions (nightly update, weekly link check, tests on push) |
| Hosting | Vercel (static site and Python serverless function), Render/Koyeb free tier (Java API) |
| Analytics | GoatCounter (free, cookie-free), JSON search logs |
| Uploads (optional) | Google Apps Script |

## Project structure

```text
site/                                       The website (deployed on Vercel)
├── index.html, browse.html, subject.html   Home, course/year listing, one subject's files
├── ask.html                                Ask Notes (hybrid search and cited answers)
├── sgpa.html, about.html, feedback.html    SGPA calculator, about, contribute/feedback
├── assets/js/app.js                        Layout, search and page rendering
├── assets/js/catalog.js                    Generated: every subject and file
├── assets/js/config.js                     Site settings (uploads, Java API, analytics, answers)
├── api/search.py                           Search function (Vercel)
├── api/_rag/embed.py                       WordPiece tokenizer and bge-small encoder
├── tools/crawl_drive.py                    Public Drive folder crawler
├── tools/build_catalog.py                  Maps Drive files to subjects (SUBJECTS list + confirmed map)
├── tools/suggest_subjects.py               Guesses subjects for unlinked files
├── tools/check_links.py                    Weekly Drive link check
├── tools/fetch_index.py, dev_server.py     Download the index and model; run everything locally
├── tools/rag/                              Text extraction, OCR, text store, index builder, evaluation, Postgres sync
├── tools/uploads/                          Apps Script for moderated student uploads
├── tests/                                  pytest suite
└── vercel.json                             Clean URLs, redirects, build step, function config
search-api/                                 Java search API (Spring Boot, Postgres + pgvector)
render.yaml                                 Render Blueprint for the Java API
```

## Getting started

### Run the site locally

```bash
git clone https://github.com/Rahul-web01/Scholarspace-main.git
cd Scholarspace-main/site
python3 -m http.server 8000
```

Open http://localhost:8000. Browsing, subject pages and the SGPA calculator work this way.

To try Ask Notes too, download the latest search index and run the small dev server, which serves the site and
`/api/search` on one port:

```bash
python3 tools/fetch_index.py
python3 tools/dev_server.py 8000
```

Cited answers need `GROQ_API_KEY` or `GEMINI_API_KEY` (free tiers), or a local model through Ollama
(`LOCAL_LLM_URL=http://localhost:11434/v1`). Without any of them, the page shows the key points.

### Run the tests

```bash
cd site && pip install pytest numpy && python -m pytest -q tests
cd ../search-api && mvn verify      # the pgvector integration test needs Docker
```

The same tests run on every push ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

### Add new study material

1. Upload the files to the public Drive folder.
2. Refresh the file lists and rebuild the catalog:

   ```bash
   cd site
   python3 tools/crawl_drive.py 1KDEa-DkdkNl6FuhUDO9upWKTaSeQlRNC tools/drive-tree.tsv
   python3 tools/crawl_drive.py 1GhW9UVlo35eLvbHPEsSv4NiCul0hkml6 tools/bba-drive-tree.tsv
   python3 tools/build_catalog.py
   ```

3. If the script prints `NOT LINKED:` lines, run `python3 tools/suggest_subjects.py` for a guessed subject per file,
   then either confirm the guesses on the Java API's admin page (`/admin/subjects.html`, written to
   `tools/subject-map.tsv` by the nightly job) or add the files to a subject in `SUBJECTS` in `tools/build_catalog.py`
   (BBD University subjects use program `B`, ITM College subjects use `I`). Optionally add a clean title in
   `tools/titles.tsv`.
4. Commit and push. The nightly workflow reads the new files and updates search.

### Rebuild the search index by hand

Needs Python 3, `poppler-utils` (for `pdftotext` and `pdfinfo`) and, for OCR,
`pip install rapidocr onnxruntime opencv-python-headless`.

```bash
cd site
python3 tools/rag/text_store.py unpack
python3 tools/rag/extract_text.py
python3 tools/rag/ocr_pages.py            # add --gpu with onnxruntime-gpu installed
python3 tools/rag/text_store.py pack
python3 tools/rag/build_index.py
```

`extract_text.py` reads local copies of the Drive folders if `SS_DATA_ROOT` / `SS_BBA_ROOT` point to them, and
otherwise downloads each file from its public Drive link.

### Student uploads (optional)

The Contribute page can send files to a Google Apps Script web app
([`tools/uploads/Code.gs`](site/tools/uploads/Code.gs)) running in the owner's Google account. Files stay
private until the owner approves them on a review page. Until the web app URL is set in `assets/js/config.js`, the
Contribute page falls back to email. Setup steps: [`tools/uploads/README.md`](site/tools/uploads/README.md).

## Java search API (optional)

[`search-api/`](search-api) is the same search as a **Spring Boot 4 / Java 21** service: Postgres full-text search
(`tsvector`, `ts_rank_cd`) and **pgvector** cosine search merged with reciprocal rank fusion, the same ranking rules,
key points and cited answers, plus the subject-mapping admin page. It has no 10-second limit and no database file in
the deployment. The site uses it when `searchApiUrl` is set in `assets/js/config.js`, and falls back to the Vercel
function if it does not answer.

Free setup:

1. Create a free Postgres with pgvector on [Neon](https://neon.tech) or [Supabase](https://supabase.com).
2. Deploy `search-api/` on [Render](https://render.com) (free web service; `render.yaml` is a ready Blueprint) or
   Koyeb. Set `DATABASE_URL` (JDBC form, `jdbc:postgresql://host/db?sslmode=require`), `DATABASE_USER`,
   `DATABASE_PASSWORD`, `ADMIN_TOKEN`, and optionally `GROQ_API_KEY` / `GEMINI_API_KEY`. Flyway creates the schema on
   first start.
3. Add the repository secret `DATABASE_URL` (the `postgresql://user:pass@host/db?sslmode=require` form). The
   nightly job then copies each new index into Postgres
   ([`tools/rag/sync_postgres.py`](site/tools/rag/sync_postgres.py)) and reads back the subjects you confirmed.
4. Put the API's address in `searchApiUrl` in `site/assets/js/config.js`.

Free Render instances sleep after 15 minutes without traffic; the first search after that takes longer, and the site
falls back to the Vercel function after 8 seconds.

## Analytics and maintenance

- **Visitors and searches**: set your [GoatCounter](https://www.goatcounter.com) code (free, no cookies) in
  `goatcounter` in `site/assets/js/config.js`. Searches with no results are counted as `ask/no-results/<question>`
  events, so you can see what students look for and don't find. Every search is also logged as one JSON line in the
  Vercel function logs.
- **Broken links**: [`.github/workflows/check-links.yml`](.github/workflows/check-links.yml) checks every Drive file
  each Monday and keeps one `broken-links` issue up to date.
- **Search quality**: the nightly run adds the evaluation table to its summary, so a change that makes search worse
  is visible the next morning.

## Roadmap

- Year-wise pages for more programmes (B.Pharm, other B.Tech branches)
- Bookmarks for favourite subjects

## Author

**Rahul Singh**, final-year B.Tech CSE student at BBD University, Lucknow

[![GitHub](https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/Rahul-web01)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-0077B5?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/rahul-singh-cs/)
[![Email](https://img.shields.io/badge/Gmail-D14836?style=for-the-badge&logo=gmail&logoColor=white)](mailto:contact.rahul82@gmail.com)

---

<div align="center">

If you found this useful, consider giving it a ⭐

</div>
