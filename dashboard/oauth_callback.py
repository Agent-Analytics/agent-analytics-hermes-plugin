"""Loopback OAuth callback used when Hermes can open a browser on this computer."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse


class _ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True


def callback_page(*, title: str, message: str, auto_close: bool = False) -> str:
    close_script = '<script>window.close();</script>' if auto_close else ''
    button_label = 'Close window' if auto_close else 'Return to Hermes'
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>"
        f"{_escape(title)}</title><style>body{{font-family:system-ui,sans-serif;background:#f3efe4;"
        "color:#101313;display:grid;place-items:center;min-height:100vh;margin:0}}"
        ".card{{background:#fff;padding:24px 28px;border-radius:18px;border:1px solid #d9d3c5;max-width:420px}}"
        "h1{{margin:0 0 8px;font-size:24px}}p{{margin:0 0 12px;color:#505757}}"
        "button{{border:1px solid #101313;background:#101313;color:#f7f2e6;border-radius:999px;"
        "padding:10px 16px;cursor:pointer}}</style></head><body><div class='card'><h1>"
        f"{_escape(title)}</h1><p>{_escape(message)}</p>"
        f"<button onclick='window.close()'>{button_label}</button></div>{close_script}</body></html>"
    )


class LoopbackOAuthServer:
    """One-shot http://127.0.0.1 callback. The browser lands here after approval."""

    def __init__(self, backend: AnyBackend, port: int = 0, host: str = '127.0.0.1'):
        self.backend = backend
        self.host = host
        self._requested_port = port
        self.httpd: Optional[_ReusableServer] = None
        self.thread: Optional[threading.Thread] = None
        self.redirect_uri = ''

    def start(self) -> str:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
                server.handle_request(self)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.httpd = _ReusableServer((self.host, self._requested_port), Handler)
        bound_host, bound_port = self.httpd.server_address[:2]
        self.redirect_uri = f'http://{bound_host}:{bound_port}/callback'
        self.thread = threading.Thread(target=self.httpd.serve_forever, name='aa-oauth-callback', daemon=True)
        self.thread.start()
        return self.redirect_uri

    def stop(self) -> None:
        httpd = self.httpd
        if httpd is None:
            return
        self.httpd = None
        httpd.shutdown()
        httpd.server_close()

    def handle_request(self, handler: BaseHTTPRequestHandler) -> None:
        parsed = urlparse(handler.path)
        if parsed.path != '/callback':
            self._send(handler, 404, callback_page(title='Not found', message='This address is only the Agent Analytics login callback.'))
            return
        query = parse_qs(parsed.query)
        code = (query.get('code') or [''])[0]
        state = (query.get('state') or [''])[0]
        error = (query.get('error') or [''])[0]
        description = (query.get('error_description') or [''])[0]
        try:
            if error:
                self.backend.fail_oauth(state, error, description)
                body = callback_page(
                    title='Login was not completed',
                    message=description or 'Return to Hermes and start login again.',
                )
                status = 400
            else:
                self.backend.complete_oauth_code(code, state)
                body = callback_page(
                    title='Login complete',
                    message='You can return to Hermes now. This window can close automatically.',
                    auto_close=True,
                )
                status = 200
        except RuntimeError as exc:
            body = callback_page(title='Login could not be completed', message=str(exc))
            status = 400
        except Exception:
            body = callback_page(
                title='Login could not be completed',
                message='Return to Hermes and start login again. This approval link is no longer valid.',
            )
            status = 400
        self._send(handler, status, body)
        threading.Thread(target=self.stop, name='aa-oauth-callback-stop', daemon=True).start()

    def _send(self, handler: BaseHTTPRequestHandler, status: int, html: str) -> None:
        payload = html.encode('utf-8')
        handler.send_response(status)
        handler.send_header('Content-Type', 'text/html; charset=utf-8')
        handler.send_header('Content-Length', str(len(payload)))
        handler.send_header('Cache-Control', 'no-store')
        handler.end_headers()
        handler.wfile.write(payload)


class AnyBackend:
    """Structural stand-in so the callback server stays easy to test."""

    def complete_oauth_code(self, code: str, state: str) -> None:
        raise NotImplementedError

    def fail_oauth(self, state: str, error: str, description: str = '') -> None:
        raise NotImplementedError


def _escape(value: str) -> str:
    return (
        str(value)
        .replace('&', '&amp;')
        .replace('<', '&lt;')
        .replace('>', '&gt;')
        .replace('"', '&quot;')
    )
