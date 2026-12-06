"""HTTP server that exposes Flashforge status for OrcaSlicer Device tab."""

from __future__ import annotations

import json
import mimetypes
import socket
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .protocol import DEFAULT_PORT, FlashforgeClient, FlashforgeError, PrinterAddress

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_BIND = "127.0.0.1"
DEFAULT_HTTP_PORT = 7788


def camera_available(host: str, port: int = 8080, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class DeviceHandler(BaseHTTPRequestHandler):
    server_version = "FlashforgeDevice/0.1"
    printer: PrinterAddress
    client: FlashforgeClient

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        # Quiet by default; bridge is meant to sit in the tray/background.
        return

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _static(self, name: str) -> None:
        path = (STATIC_DIR / name).resolve()
        if not str(path).startswith(str(STATIC_DIR.resolve())) or not path.is_file():
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        data = path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(path))
        self._send(200, data, ctype or "application/octet-stream")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        host_override = query.get("host", [None])[0]
        port_override = query.get("port", [None])[0]
        client = self.client
        if host_override:
            port = int(port_override) if port_override else self.printer.port
            client = FlashforgeClient(PrinterAddress(host_override, port))

        try:
            if path == "/":
                self._static("index.html")
                return
            if path == "/app.js":
                self._static("app.js")
                return
            if path == "/style.css":
                self._static("style.css")
                return
            if path == "/api/health":
                self._json(200, {"ok": True, "host": client.address.ip, "port": client.address.port})
                return
            if path == "/api/probe":
                self._json(200, client.probe())
                return
            if path == "/api/info":
                self._json(200, client.get_info())
                return
            if path == "/api/status":
                self._json(200, client.get_status())
                return
            if path == "/api/temp":
                self._json(200, client.get_temp())
                return
            if path == "/api/progress":
                self._json(200, client.get_progress())
                return
            if path == "/api/head":
                self._json(200, client.get_head_position())
                return
            if path == "/api/snapshot":
                snap = client.snapshot()
                snap["camera"] = {
                    "available": camera_available(client.address.ip),
                    "url": f"http://{client.address.ip}:8080/?action=stream",
                }
                self._json(200, snap)
                return
            if path == "/api/config":
                self._json(
                    200,
                    {
                        "host": client.address.ip,
                        "port": client.address.port,
                        "camera_url": f"http://{client.address.ip}:8080/?action=stream",
                        "camera_available": camera_available(client.address.ip),
                    },
                )
                return
            self._send(404, b"Not found", "text/plain; charset=utf-8")
        except FlashforgeError as exc:
            self._json(502, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"ok": False, "error": str(exc)})


def make_server(
    printer_host: str,
    printer_port: int = DEFAULT_PORT,
    bind: str = DEFAULT_BIND,
    http_port: int = DEFAULT_HTTP_PORT,
) -> ThreadingHTTPServer:
    address = PrinterAddress(printer_host, printer_port)
    client = FlashforgeClient(address)
    handler = partial(DeviceHandler)
    httpd = ThreadingHTTPServer((bind, http_port), handler)
    # Attach shared state expected by DeviceHandler
    DeviceHandler.printer = address
    DeviceHandler.client = client
    return httpd


def serve(
    printer_host: str,
    printer_port: int = DEFAULT_PORT,
    bind: str = DEFAULT_BIND,
    http_port: int = DEFAULT_HTTP_PORT,
) -> None:
    httpd = make_server(printer_host, printer_port, bind, http_port)
    url = f"http://{bind}:{http_port}/"
    print(f"Flashforge device bridge for {printer_host}:{printer_port}")
    print(f"OrcaSlicer Device UI → {url}")
    print("Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        httpd.server_close()
