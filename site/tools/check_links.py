#!/usr/bin/env python3
"""Check that every Google Drive file on the site still opens.

    python3 tools/check_links.py [report.md]

Reads assets/js/catalog.js, asks Drive for each file's page and lists the ones that no longer open
(deleted, made private or moved to the bin). Exit code 1 when something is broken, so the weekly
GitHub Action can open an issue with the report.
"""
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.dirname(HERE)
CATALOG = os.path.join(SITE, "assets", "js", "catalog.js")
URL = "https://drive.google.com/file/d/%s/view"


def load_catalog(path=CATALOG):
    text = open(path, encoding="utf8").read()
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def site_files(cat):
    """[(file id, title, subject name)] for every file shown on the site, each id once."""
    seen, out = set(), []
    for s in cat["subjects"]:
        for f in s.get("files", []):
            if f["id"] not in seen:
                seen.add(f["id"])
                out.append((f["id"], f.get("t", ""), s["name"]))
    return out


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect to the sign-in page means the file is no longer public


_opener = urllib.request.build_opener(NoRedirect)


def status(fid, tries=4):
    """HTTP status of the file's Drive page: 200 = opens, 404 = gone, 302 to the sign-in page = private.
    Google answers too many quick requests with a redirect to its "sorry" page or 429: wait and try again."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(URL % fid, method="HEAD", headers={"User-Agent": "Mozilla/5.0 link-check"})
            with _opener.open(req, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            where = e.headers.get("Location", "") if e.headers else ""
            throttled = e.code in (429, 500, 502, 503) or (e.code in (301, 302, 303) and "accounts.google" not in where)
            if throttled and attempt < tries - 1:
                time.sleep(2 ** attempt * 5)
                continue
            return e.code
        except OSError:
            if attempt == tries - 1:
                return 0
            time.sleep(5)
    return 0


def main():
    files = site_files(load_catalog())
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        codes = list(pool.map(lambda f: status(f[0]), files))
    broken = []
    for f, c in zip(files, codes):  # check every failure again, slowly, so a busy moment is not reported
        if c != 200:
            time.sleep(2)
            c = status(f[0])
            if c != 200:
                broken.append((f, c))
    reason = {404: "deleted or moved to the bin", 0: "no answer from Drive"}
    lines = [f"Checked {len(files)} Drive files: {len(broken)} don't open.", ""]
    for (fid, title, subject), code in broken:
        why = reason.get(code, "not public any more" if code in (301, 302, 303, 401, 403) else f"HTTP {code}")
        lines.append(f"- **{subject}**: {title} ({why}) {URL % fid}")
    report = "\n".join(lines)
    print(report)
    if len(sys.argv) > 1:
        open(sys.argv[1], "w", encoding="utf8").write(report + "\n")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
