"""Upload a file via Flashforge TCP 8899 (FlashPrint-compatible M28 sequence)."""

from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path

DEFAULT_PORT = 8899
# FlashPrint AD3 capture: ~64 KiB data writes, no padding, ~0.5 s before M29.
CHUNK = 65536
TIMEOUT = 300.0
PRE_M29_SETTLE = 0.5


def exchange(sock: socket.socket, payload: bytes, wait_ok: bool = True) -> str:
    sock.sendall(payload)
    data = b""
    sock.settimeout(TIMEOUT)
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        try:
            chunk = sock.recv(8192)
        except socket.timeout:
            break
        if not chunk:
            break
        data += chunk
        text = data.decode("utf-8", errors="replace")
        if not wait_ok or "ok" in text.lower() or "ack" in text.lower() or "Error" in text:
            break
    return data.decode("utf-8", errors="replace")


def upload(host: str, path: Path, start: bool = False, port: int = DEFAULT_PORT) -> None:
    raw = path.read_bytes()
    name = path.name
    print(f"Uploading {name} ({len(raw)} bytes, chunk={CHUNK}) to {host}:{port} ...")

    with socket.create_connection((host, port), timeout=10) as sock:
        sock.settimeout(TIMEOUT)
        print("M601:", repr(exchange(sock, b"~M601 S1\r\n")[:120]))

        cmd = f"~M28 {len(raw)} 0:/user/{name}\r\n".encode("ascii")
        resp = exchange(sock, cmd)
        print("M28:", repr(resp[:200]))
        if "Error" in resp or "ok" not in resp.lower():
            raise RuntimeError(f"M28 failed: {resp}")

        sent = 0
        while sent < len(raw):
            piece = raw[sent : sent + CHUNK]
            sock.sendall(piece)
            sent += len(piece)
            if sent == len(raw) or sent % (CHUNK * 4) == 0:
                print(f"  {sent}/{len(raw)} bytes")

        time.sleep(PRE_M29_SETTLE)
        m29 = exchange(sock, b"~M29\r\n", wait_ok=True)
        print("M29:", repr(m29[:200]))
        if "Error" in m29 or "Not Aviable" in m29 or "Not Available" in m29:
            raise RuntimeError(f"M29 failed: {m29}")

        # On AD3, M23 selects and starts the job. Only send it for --start.
        if start:
            m23 = exchange(sock, f"~M23 0:/user/{name}\r\n".encode("ascii"))
            print("M23:", repr(m23[:200]))
            if "Size: 0" in m23:
                raise RuntimeError("Upload appears empty on printer (Size: 0)")

        print("M602:", repr(exchange(sock, b"~M602\r\n")[:120]))
    print("Done.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--host", required=True)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--start", action="store_true", help="Start print after upload (M23)")
    args = p.parse_args(argv)
    upload(args.host, args.file, start=args.start, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
