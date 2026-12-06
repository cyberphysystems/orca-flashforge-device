"""CLI entry: python -m flashforge_device --host 192.168.88.208"""

from __future__ import annotations

import argparse
import sys

from .protocol import DEFAULT_PORT
from .server import DEFAULT_BIND, DEFAULT_HTTP_PORT, serve


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flashforge-device",
        description="Local Flashforge device UI for OrcaSlicer Device tab (issue #6106).",
    )
    p.add_argument("--host", required=True, help="Printer IP / hostname (print_host in Orca)")
    p.add_argument("--printer-port", type=int, default=DEFAULT_PORT, help="Flashforge TCP port (default 8899)")
    p.add_argument("--bind", default=DEFAULT_BIND, help="HTTP bind address (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT, help="HTTP port for Device UI (default 7788)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    serve(
        printer_host=args.host,
        printer_port=args.printer_port,
        bind=args.bind,
        http_port=args.port,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
