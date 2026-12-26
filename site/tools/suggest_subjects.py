#!/usr/bin/env python3
"""Guess the subject of every Drive file that no subject owns yet ("NOT LINKED" in build_catalog.py).

    python3 tools/suggest_subjects.py            # writes tools/subject-suggestions.json and prints a summary

Signals, added up per subject:
  * siblings     other files in the same Drive folder already belong to that subject (strongest)
  * folder path  words of the folders and file name that match the subject's name, alias or code
  * first page   words of the file's first pages (when their text was already extracted) that match the words
                 typical of the subject's own files
The top three guesses go to the admin page of the Java search API (search-api, /admin/subjects), where one click
confirms a guess. Confirmed choices are written to tools/subject-map.tsv by the nightly job and picked up by
build_catalog.py, so the file appears on the site the next night - no editing of SUBJECTS by hand.
"""
import collections
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_catalog as bc  # noqa: E402

OUT = os.path.join(HERE, "subject-suggestions.json")
CACHE = os.path.join(HERE, "rag", ".cache")
GENERIC = {"unit", "units", "notes", "note", "complete", "handwritten", "combined", "pdf", "file", "files", "year",
           "sem", "semester", "module", "modules", "lecture", "part", "chapter", "aktu", "bbdu", "bbd", "itm", "btech",
           "tech", "cse", "gateway", "classes", "one", "shot", "question", "questions", "paper", "papers", "solution",
           "solutions", "important", "odd", "even", "first", "second", "third", "fourth", "scanned", "new", "final"}


def tokens(text):
    return [w for w in re.findall(r"[a-z][a-z0-9]+", text.lower()) if w not in bc.STOP and w not in GENERIC and len(w) > 2]


def first_pages(fid, n=2):
    path = os.path.join(CACHE, fid + ".json")
    if not os.path.exists(path):
        return ""
    try:
        return " ".join(json.load(open(path, encoding="utf8"))["pages"][:n])
    except (OSError, ValueError, KeyError):
        return ""


def subject_profiles(subjects, owner, files):
    """{subject id: (name words, Counter of words typical of its files)}"""
    by_subject = collections.defaultdict(list)
    for p, sid in owner.items():
        by_subject[sid].append(p)
    profiles = {}
    for s in subjects:
        name = set(tokens(s["name"] + " " + s.get("alias", "") + " " + s.get("code", "")))
        words = collections.Counter()
        for p in by_subject.get(s["id"], []):
            words.update(set(tokens(p)))
            words.update(set(tokens(first_pages(files[p], 1))))
        profiles[s["id"]] = (name, words, max(1, len(by_subject.get(s["id"], []))))
    return profiles


def suggest(path, fid, subjects, owner, profiles, text=""):
    """[(score, subject id, reasons)] best first for one unlinked file."""
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    siblings = collections.Counter(sid for p, sid in owner.items() if folder and p.rsplit("/", 1)[0] == folder)
    path_words = set(tokens(path))
    text_words = set(tokens(text))
    scored = []
    for s in subjects:
        name, typical, n_files = profiles[s["id"]]
        score, why = 0.0, []
        if siblings.get(s["id"]):
            score += 3.0 * siblings[s["id"]] / sum(siblings.values())
            why.append(f"{siblings[s['id']]} file(s) in the same folder")
        hit = path_words & name
        if hit:
            score += 2.0 * len(hit) / len(name)
            why.append("folder/file name: " + ", ".join(sorted(hit)))
        common = {w for w in path_words | text_words if typical.get(w, 0) / n_files >= 0.3}
        if common:
            score += min(1.5, 0.15 * len(common))
            why.append("words typical of its files: " + ", ".join(sorted(common)[:6]))
        if score > 0:
            scored.append((round(score, 3), s["id"], "; ".join(why)))
    scored.sort(key=lambda r: -r[0])
    return scored


def main():
    tree = []
    for name, prefix in bc.TREES:
        path = os.path.join(HERE, name)
        if os.path.exists(path):
            for line in open(path, encoding="utf8"):
                if line.strip():
                    p, k, i = line.rstrip("\n").split("\t")
                    tree.append([(prefix + p).rstrip("/"), k, i])
    files = {p: i for p, k, i in tree if k == "file" and not bc.EXCLUDE.search(p)}
    folders = {p: i for p, k, i in tree if k == "folder"}
    subjects = [dict(s) for s in bc.SUBJECTS]
    bc.apply_subject_map(subjects, bc.load_subject_map())
    owner, _ = bc.assign(subjects, files, folders)
    names = {s["id"]: s["name"] for s in subjects}
    profiles = subject_profiles(subjects, owner, files)
    out = []
    for p in sorted(x for x in files if x not in owner):
        top = suggest(p, files[p], subjects, owner, profiles, first_pages(files[p]))[:3]
        total = sum(sc for sc, _, _ in top) or 1
        out.append({"fileId": files[p], "path": p, "suggestions": [
            {"subject": sid, "name": names[sid], "score": sc, "confidence": round(sc / total, 2), "why": why}
            for sc, sid, why in top]})
    json.dump(out, open(OUT, "w", encoding="utf8"), ensure_ascii=False, indent=1)
    print(f"{len(out)} unlinked file(s); suggestions -> {os.path.relpath(OUT, os.path.dirname(HERE))}")
    for item in out[:20]:
        best = item["suggestions"][0]["name"] if item["suggestions"] else "no guess"
        print(f"  {item['path']}  ->  {best}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
