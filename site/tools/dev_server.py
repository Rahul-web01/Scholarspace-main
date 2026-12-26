#!/usr/bin/env python3
"""Run the whole site locally, Ask Notes included: static files plus /api/search on one port.

    python3 tools/dev_server.py [port]      # then open http://localhost:8000

Uses api/_rag/index.db if present (build it with tools/rag/build_index.py or download it with
tools/fetch_index.py). Set GROQ_API_KEY or GEMINI_API_KEY to try the cited answers.
"""
import http.server
import os
import sys

SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SITE, "api"))
import search  # noqa: E402


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=SITE, **kwargs)

    def do_GET(self):
        if self.path.startswith("/api/search"):
            return search.handler.do_GET(self)
        path = self.path.split("?", 1)[0]
        if "." not in os.path.basename(path) and path != "/":  # clean URLs, like Vercel: /ask -> ask.html
            self.path = path + ".html" + self.path[len(path):]
        return super().do_GET()

    _send = search.handler._send


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"ScholarSpace on http://localhost:{port}")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
