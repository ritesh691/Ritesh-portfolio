"""Local portfolio preview. Start with Python 3.10+ and stop with Ctrl+C."""
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import mimetypes
import re
import secrets
from urllib.parse import quote, urlsplit
from http.client import HTTPSConnection, HTTPException

SITE = Path(__file__).resolve().parent
INBOX = SITE.parent / "Ritesh-Portfolio-Inbox"
MARKER = b'<form id="message-form"'
ENABLED = b'<form data-local-inbox="true" id="message-form"'


def deliver(fields, site_url):
    """Post once to the portfolio's configured recipient, never to a client-supplied address."""
    page = (SITE / "index.html").read_text(encoding="utf-8")
    alternate = re.search(r'data-formspree-id="([^"]+)"', page)
    target = re.search(r'href="mailto:([^"?]+)"', page)
    if alternate:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", alternate[1]):
            return "configuration"
        host, path, data = "formspree.io", "/f/" + alternate[1], fields
    else:
        if not target or not re.fullmatch(r"[\w.+-]+@[\w.-]+", target[1]):
            return "configuration"
        host, path = "formsubmit.co", "/ajax/" + quote(target[1], safe="@.")
        data = dict(fields, _url=site_url, _subject="Ritesh Prasad portfolio contact form")
    # Retry only if no HTTP request has been sent. Never replay an uncertain POST.
    for attempt in range(2):
        conn = HTTPSConnection(host, timeout=6)
        try:
            conn.connect()
        except (OSError, HTTPException):
            conn.close()
            if attempt:
                return "offline"
        else:
            break
    try:
        conn.sock.settimeout(45)
        conn.request("POST", path,
                     body=json.dumps(data).encode(), headers={
                         "Content-Type": "application/json", "Accept": "application/json",
                         "User-Agent": "RiteshPortfolio/1.0",
                         "Referer": site_url, "Origin": site_url.rstrip("/")
                     })
        response = conn.getresponse()
        if response.status in (401, 403):
            return "blocked"
        if 300 <= response.status < 400:
            return "redirect"
        if response.status == 429:
            return "busy"
        if response.status >= 500:
            return "unavailable"
        result = json.loads(response.read(32768))
        if not isinstance(result, dict):
            return "invalid"
        if re.search(r"activat|verify your email|confirm your email", str(result.get("message", "")), re.I):
            return "activation"
        accepted = result.get("ok") is True if alternate else str(result.get("success")).lower() == "true"
        if 200 <= response.status < 300 and accepted:
            return "accepted"
        return "rejected"
    except TimeoutError:
        return "timeout"
    except ValueError:
        return "invalid"
    except (HTTPException, OSError):
        return "interrupted"
    finally:
        conn.close()


class Preview(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, data=b"", mime="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.authority:
            return self.respond(403)
        name = urlsplit(self.path).path.removeprefix("/") or "index.html"
        if name not in ("index.html", "script.js", "style.css") and not re.fullmatch(
            r"assets/[\w-]+\.(?:css|js|svg|png|jpe?g|ttf|pdf|txt)", name
        ):
            return self.respond(404)
        target = (SITE / name).resolve()
        if not target.is_relative_to(SITE) or not target.is_file():
            return self.respond(404)
        data = target.read_bytes()
        if name == "index.html":
            data = data.replace(MARKER, ENABLED, 1)
        mime = {".js": "text/javascript; charset=utf-8", ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}.get(target.suffix)
        self.respond(200, data, mime or mimetypes.guess_type(name)[0] or "application/octet-stream")

    def do_POST(self):
        if self.path not in ("/contact", "/contact/send"):
            return self.respond(404)
        if (self.headers.get("Host") != self.server.authority or
                self.headers.get("Origin") != "http://" + self.server.authority or
                self.headers.get_content_type() != "application/json"):
            return self.respond(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 12288:
                return self.respond(413)
            fields = json.loads(self.rfile.read(size))
            name, address, message = (fields[k].strip() for k in ("name", "email", "message"))
            if (not 0 < len(name) <= 80 or not 0 < len(message) <= 1200 or len(address) > 150
                    or not re.fullmatch(r"[^\s@]+@[^\s@]+", address) or re.search(r"[\r\n]", name)):
                return self.respond(400)
        except (KeyError, AttributeError, ValueError, TypeError):
            return self.respond(400)
        status = "local"
        if self.path == "/contact/send":
            try:
                status = deliver({"name": name, "email": address, "message": message},
                                 "http://" + self.server.authority + "/")
            except OSError:
                status = "unavailable"
            if status == "accepted":
                return self.respond(200, b'{"delivery":"accepted"}', "application/json")
        # Retain only test submissions and messages without an email acknowledgement.
        now = datetime.now().astimezone()
        filename = now.strftime("%Y-%m-%d_%H-%M-%S_") + secrets.token_hex(5) + ".txt"
        try:
            INBOX.mkdir(exist_ok=True, mode=0o700)
            with (INBOX / filename).open("x", encoding="utf-8") as f:
                f.write(f"Email status: {status}\nReceived {now.isoformat()}\nFrom {name} <{address}>\n\n{message}\n")
        except OSError:
            return self.respond(500)
        self.respond(201, json.dumps({"saved": True, "delivery": status}).encode(), "application/json")


def start(port=8765):
    server = ThreadingHTTPServer(("127.0.0.1", port), Preview)
    server.authority = "127.0.0.1:" + str(server.server_port)
    return server


if __name__ == "__main__":
    with start() as server:
        print("Open http://" + server.authority + "/#contact", flush=True)
        print("Local inbox:", INBOX, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
