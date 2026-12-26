#!/usr/bin/env python3
"""Download the latest search index (the "search-index" GitHub release asset) into api/_rag/index.db, and, for
local runs, the question encoder (bge-small-en-v1.5, 34 MB, from Hugging Face) into api/_rag/model/.

Runs as Vercel's build command, so the index is bundled with the search function without being committed to Git.
On Vercel the model is NOT bundled: numpy + onnxruntime + index + model would pass the 225 MB function limit, so
api/search.py downloads the model into /tmp on a cold start instead (about a second from inside AWS).
The nightly GitHub Action uploads a new index to the release before it pushes, and every push redeploys.
If a download fails the build still succeeds: api/search.py then downloads what is missing itself on first use.
"""
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
RAG = os.path.join(os.path.dirname(HERE), "api", "_rag")
OUT = os.path.join(RAG, "index.db")
sys.path.insert(0, RAG)
import embed  # noqa: E402
URL = os.environ.get("INDEX_URL",
                     "https://github.com/Rahul-web01/Scholarspace-main/releases/download/search-index/index.db")


def fetch_model():
    for attempt in range(3):
        try:
            embed.download_model(os.path.join(RAG, "model"))
            print("downloaded the question encoder")
            return
        except OSError as e:
            print(f"model download failed ({e}), attempt {attempt + 1} of 3")
            time.sleep(5)


def main():
    if os.environ.get("VERCEL"):
        print("on Vercel: the search function downloads the question encoder at run time")
    else:
        fetch_model()
    if os.path.exists(OUT) and os.environ.get("KEEP_LOCAL_INDEX"):
        print("keeping the local index")
        return 0
    for attempt in range(3):
        try:
            tmp = OUT + ".part"
            with urllib.request.urlopen(URL, timeout=120) as r, open(tmp, "wb") as f:
                while True:
                    block = r.read(1 << 20)
                    if not block:
                        break
                    f.write(block)
            os.replace(tmp, OUT)
            print(f"downloaded the search index ({os.path.getsize(OUT) / 1e6:.1f} MB)")
            return 0
        except OSError as e:
            print(f"download failed ({e}), attempt {attempt + 1} of 3")
            time.sleep(5)
    print("could not download the index; the search function will fetch it on first use")
    return 0


if __name__ == "__main__":
    sys.exit(main())
