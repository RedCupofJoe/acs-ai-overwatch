"""Small test-range page. The outside probe reads it nineteen times an hour."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BLURB = (
    "AI is already useful in this test range: it reads the alerts, "
    "compares them with the week's probes, and helps decide when the campaign is real."
)
PAGE = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Test range</title>
  <style>
    body {{ font-family: sans-serif; margin: 3rem auto; max-width: 36rem; line-height: 1.5; color: #1a1a1a; }}
    h1 {{ font-size: 1.4rem; }}
  </style>
</head>
<body>
  <h1>Test range</h1>
  <p>{BLURB}</p>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            body = json.dumps({"status": "ok", "service": "ai-blurb"}).encode()
            content_type = "application/json"
        elif path == "/":
            body = PAGE.encode()
            content_type = "text/html; charset=utf-8"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        return


def main() -> None:
    port = int(os.getenv("PORT", "8080"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
