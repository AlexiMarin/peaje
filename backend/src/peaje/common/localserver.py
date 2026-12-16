"""HTTP server for the local-network deployment (Docker). Stdlib only: no framework, no dependencies.

It turns each request into an API Gateway HTTP API event and calls the same Router the Lambda uses.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from peaje.common import log
from peaje.common.router import Router

MAX_BODY_BYTES = 256 * 1024


def build_event(router: Router, method: str, target: str, headers: dict, body: bytes, host: str) -> dict | None:
    """Return the API Gateway event of a request, or None when no route matches."""
    url = urlsplit(target)
    matched = router.match(method, url.path)
    if matched is None:
        return None
    route_key, path_params = matched
    return {
        "version": "2.0",
        "routeKey": route_key,
        "rawPath": url.path,
        "pathParameters": path_params,
        "queryStringParameters": dict(parse_qsl(url.query)) or None,
        "headers": {name.lower(): value for name, value in headers.items()},
        "body": body.decode("utf-8", errors="replace") if body else None,
        "isBase64Encoded": False,
        "requestContext": {"domainName": host, "http": {"method": method, "path": url.path}},
    }


def serve(router: Router, port: int | None = None) -> None:
    """Serve the router on 0.0.0.0:port until interrupted."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "peaje"

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                self._send({"statusCode": 413, "headers": {}, "body": ""})
                return
            body = self.rfile.read(length) if length else b""
            event = build_event(router, self.command, self.path, dict(self.headers.items()), body,
                                self.headers.get("Host", ""))
            if event is None:
                answer = {"statusCode": 404, "headers": {"Content-Type": "application/json"},
                          "body": json.dumps({"error": {"code": "NOT_FOUND", "message": "Not found."}})}
            else:
                answer = router(event)
            self._send(answer)

        def _send(self, answer: dict) -> None:
            payload = (answer.get("body") or "").encode("utf-8")
            self.send_response(answer["statusCode"])
            for name, value in (answer.get("headers") or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = _handle

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            status = args[1] if len(args) > 1 else ""
            log.info("http", client=self.client_address[0], request=self.requestline, status=status)

    port = port or int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104 (container port)
    log.info("listening", port=port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
