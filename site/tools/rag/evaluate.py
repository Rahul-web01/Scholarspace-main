#!/usr/bin/env python3
"""Measure how good Ask Notes search is.

    python3 tools/rag/evaluate.py                 # all modes, summary table
    python3 tools/rag/evaluate.py --mode hybrid -v  # one mode, every question with its rank
    python3 tools/rag/evaluate.py --min-hit5 0.6  # exit 1 if hybrid top-5 accuracy falls below 60% (for CI)

Question sets in tools/rag/eval/, one JSON object per line with the file and page that answers it:
  {"q": "...", "file": "<Drive file id>", "page": 14, ...}
  questions.jsonl    50 questions a local LLM (llama3.2) wrote from 50 random passages (38 subjects, 15 from scanned pages)
  paraphrased.jsonl  the same 50 rewritten in other words (synonyms instead of the textbook terms), which is where
                     keyword search struggles and meaning search should help
Add real student questions (for example from the "no results" events in analytics) over time.

Metrics (results are the 6 passages a student sees):
  top-5 file   the right file is in the first 5 results
  top-5 page   the right file and page (+-1) is in the first 5 results
  MRR          mean of 1 / rank of the first result from the right file (0 if not shown)
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(os.path.dirname(HERE))
EVAL = os.path.join(HERE, "eval")
QUESTIONS = os.path.join(EVAL, "questions.jsonl")
SETS = ["questions", "paraphrased"]
sys.path.insert(0, os.path.join(SITE, "api"))


def load(path=QUESTIONS):
    with open(path, encoding="utf8") as f:
        return [json.loads(line) for line in f if line.strip()]


def first_rank(results, item, page_tolerance=None):
    for i, r in enumerate(results, 1):
        if r["fileId"] == item["file"] and (page_tolerance is None or abs(r["page"] - item["page"]) <= page_tolerance):
            return i
    return None


def evaluate(questions, mode, search_fn):
    rows = []
    for item in questions:
        results = search_fn(item["q"], mode=mode)["results"]
        rows.append((item, first_rank(results, item), first_rank(results, item, 1)))
    n = len(rows) or 1
    return {
        "mode": mode,
        "top5_file": sum(1 for _, r, _ in rows if r and r <= 5) / n,
        "top5_page": sum(1 for _, _, r in rows if r and r <= 5) / n,
        "mrr": sum(1 / r for _, r, _ in rows if r) / n,
        "rows": rows,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["bm25", "vector", "hybrid"])
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--min-hit5", type=float, default=None)
    ap.add_argument("--set", choices=SETS, help="one question set (default: all)")
    ap.add_argument("--json", help="also write the summary to this file")
    args = ap.parse_args()
    import search  # api/search.py
    summaries = []
    print("| Questions | Mode | Top-5 (file) | Top-5 (page ±1) | MRR |\n|---|---|---|---|---|")
    for name in [args.set] if args.set else SETS:
        questions = load(os.path.join(EVAL, name + ".jsonl"))
        for m in [args.mode] if args.mode else ["bm25", "vector", "hybrid"]:
            s = evaluate(questions, m, search.search)
            s["set"] = name
            summaries.append(s)
            print(f"| {name} ({len(questions)}) | {m} | {s['top5_file']:.0%} | {s['top5_page']:.0%} | {s['mrr']:.2f} |")
    if args.verbose:
        for s in summaries:
            print(f"\n{s['set']} / {s['mode']}:")
            for item, r, _ in s["rows"]:
                print(f"  {str(r or '-'):>2}  {item['q']}")
    if args.json:
        json.dump([{k: v for k, v in s.items() if k != "rows"} for s in summaries], open(args.json, "w"), indent=2)
    hybrid = next((s for s in summaries if s["mode"] == "hybrid"), summaries[-1])
    if args.min_hit5 is not None and hybrid["top5_file"] < args.min_hit5:
        print(f"\nTop-5 accuracy {hybrid['top5_file']:.0%} is below the minimum {args.min_hit5:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
