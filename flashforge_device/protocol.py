"""Flashforge legacy TCP protocol (port 8899).

Commands match the unofficial Finder/Adventurer API used by
https://github.com/01F0/flashforge-finder-api and OrcaSlicer Flashforge print host.
"""

from __future__ import annotations

import re
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, TypeVar


DEFAULT_PORT = 8899
BUFFER_SIZE = 8192
TIMEOUT_SECONDS = 5.0

CMD_CONTROL = "~M601 S1\r\n"
CMD_INFO = "~M115\r\n"
CMD_HEAD = "~M114\r\n"
CMD_TEMP = "~M105\r\n"
CMD_PROGRESS = "~M27\r\n"
CMD_STATUS = "~M119\r\n"
CMD_RELEASE = "~M602\r\n"
CMD_PAUSE = "~M25\r\n"
CMD_RESUME = "~M24\r\n"
CMD_STOP = "~M26\r\n"

T = TypeVar("T")


@dataclass
class PrinterAddress:
    ip: str
    port: int = DEFAULT_PORT


class FlashforgeError(RuntimeError):
    pass


class FlashforgeClient:
    """Thread-safe client. One TCP session per control block (M601 … cmds … M602).

    Adventurer firmware accepts a single console client. Opening a fresh socket for
    every M601/command/M602 (and doing that four times per snapshot) overwhelms it —
    especially after pause — and surfaces as connection refused.
    """

    def __init__(self, address: PrinterAddress, timeout: float = TIMEOUT_SECONDS) -> None:
        self.address = address
        self.timeout = timeout
        self._lock = threading.Lock()

    def _connect(self, attempts: int = 5) -> socket.socket:
        last: OSError | None = None
        for i in range(attempts):
            try:
                sock = socket.create_connection((self.address.ip, self.address.port), timeout=self.timeout)
                sock.settimeout(self.timeout)
                return sock
            except OSError as exc:
                last = exc
                time.sleep(0.4 * (i + 1))
        raise FlashforgeError(f"Cannot reach {self.address.ip}:{self.address.port}: {last}") from last

    def _send_recv(self, sock: socket.socket, message: bytes, *, binary: bool = False, max_bytes: int = 200_000) -> bytes:
        sock.sendall(message)
        if binary:
            sock.settimeout(1.2)
        chunks: list[bytes] = []
        idle = 0
        while sum(len(c) for c in chunks) < max_bytes:
            try:
                chunk = sock.recv(BUFFER_SIZE)
            except socket.timeout:
                if binary:
                    idle += 1
                    if chunks:
                        break
                    if idle > 3:
                        break
                    continue
                break
            if not chunk:
                break
            chunks.append(chunk)
            if binary:
                continue
            text = b"".join(chunks).decode("utf-8", errors="replace")
            if "ok" in text.lower() or len(text) > 2048:
                break
        sock.settimeout(self.timeout)
        return b"".join(chunks)

    def _with_control(self, fn: Callable[[socket.socket], T], *, attempts: int = 5) -> T:
        with self._lock:
            sock = self._connect(attempts)
            try:
                self._send_recv(sock, CMD_CONTROL.encode("ascii"))
                try:
                    return fn(sock)
                finally:
                    try:
                        self._send_recv(sock, CMD_RELEASE.encode("ascii"))
                    except OSError:
                        pass
            finally:
                try:
                    sock.close()
                except OSError:
                    pass

    def _exchange_on(self, sock: socket.socket, message: str) -> str:
        payload = message.encode("ascii") if isinstance(message, str) else message
        if isinstance(payload, str):
            payload = payload.encode("ascii")
        return self._send_recv(sock, payload).decode("utf-8", errors="replace")

    def _controlled(self, command: str, *, attempts: int = 5) -> str:
        return self._with_control(lambda sock: self._exchange_on(sock, command), attempts=attempts)

    def _controlled_raw(self, command: str, *, binary: bool = False, attempts: int = 5) -> bytes:
        payload = command.encode("ascii") if isinstance(command, str) else command
        if not payload.endswith(b"\r\n"):
            payload += b"\r\n"

        def run(sock: socket.socket) -> bytes:
            return self._send_recv(sock, payload, binary=binary)

        return self._with_control(run, attempts=attempts)

    def raw(self, command: str) -> str:
        return self._controlled(command if command.endswith("\r\n") else command + "\r\n")

    @staticmethod
    def _extract_preview(raw: bytes) -> tuple[bytes, str] | None:
        bmp = raw.find(b"BM")
        png = raw.find(b"\x89PNG\r\n\x1a\n")
        if bmp >= 0 and (png < 0 or bmp < png):
            if len(raw) < bmp + 6:
                return None
            size = int.from_bytes(raw[bmp + 2 : bmp + 6], "little")
            if size < 54 or size > 500_000:
                size = len(raw) - bmp
            return raw[bmp : bmp + size], "image/bmp"
        if png >= 0:
            return raw[png:], "image/png"
        return None

    @staticmethod
    def preview_path(filename: str) -> str:
        name = filename.strip().lstrip("/")
        if name.startswith("data/"):
            return "/" + name
        if name.startswith("0:/user/"):
            name = name[len("0:/user/") :]
        return f"/data/{name}"

    def get_preview(self, filename: str) -> tuple[bytes, str]:
        path = self.preview_path(filename)
        raw = self._controlled_raw(f"~M662 {path}", binary=True)
        preview = self._extract_preview(raw)
        if not preview:
            raise FlashforgeError(f"No preview for {path}")
        return preview

    def pause(self) -> dict[str, Any]:
        raw = self._controlled(CMD_PAUSE, attempts=8)
        return {"ok": "ok" in raw.lower(), "cmd": "pause", "response": raw.strip()}

    def resume(self) -> dict[str, Any]:
        raw = self._controlled(CMD_RESUME, attempts=8)
        return {"ok": "ok" in raw.lower(), "cmd": "resume", "response": raw.strip()}

    def stop(self) -> dict[str, Any]:
        raw = self._controlled(CMD_STOP, attempts=8)
        return {"ok": "ok" in raw.lower(), "cmd": "stop", "response": raw.strip()}

    @staticmethod
    def _field(raw: str, field: str) -> str | None:
        # Match start-of-line labels only so "Status" does not hit "MachineStatus".
        match = re.search(rf"(?:^|\r?\n){re.escape(field)}: ?(.+?)(?:\r?\n|$)", raw)
        return match.group(1).strip() if match else None

    def _parse_info(self, raw: str) -> dict[str, str]:
        info: dict[str, str] = {}
        mapping = {
            "Type": ("Machine Type", "Type"),
            "Name": ("Machine Name", "Name"),
            "Firmware": ("Firmware",),
            "SN": ("SN",),
            "X": ("X",),
            "Tool Count": ("Tool Count",),
        }
        for key, aliases in mapping.items():
            for alias in aliases:
                value = self._field(raw, alias)
                if value:
                    info[key] = value
                    break
        info["_raw"] = raw.strip()
        return info

    def _parse_status(self, raw: str) -> dict[str, str]:
        status: dict[str, str] = {}
        for field in ("MachineStatus", "MoveMode", "Endstop", "Status", "CurrentFile", "LED"):
            value = self._field(raw, field)
            if value:
                status[field] = value
        status["_raw"] = raw.strip()
        return status

    def _parse_temp(self, raw: str) -> dict[str, Any]:
        nozzle = re.search(r"T0:(-?\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)", raw)
        bed = re.search(r"B:(-?\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)", raw)
        result: dict[str, Any] = {"_raw": raw.strip()}
        if nozzle:
            result["Temperature"] = float(nozzle.group(1))
            result["TargetTemperature"] = float(nozzle.group(2))
        if bed:
            result["BedTemperature"] = float(bed.group(1))
            result["BedTargetTemperature"] = float(bed.group(2))
        return result

    def _parse_progress(self, raw: str) -> dict[str, Any]:
        match = re.search(r"(\d+)\s*/\s*(\d+)", raw)
        printed = int(match.group(1)) if match else 0
        total = int(match.group(2)) if match else 0
        if total == 100 and printed <= 100:
            percentage = printed
        else:
            percentage = int(printed / total * 100) if total else 0
        return {
            "BytesPrinted": printed,
            "BytesTotal": total,
            "PercentageCompleted": percentage,
            "_raw": raw.strip(),
        }

    def get_info(self) -> dict[str, str]:
        return self._parse_info(self._controlled(CMD_INFO))

    def get_status(self) -> dict[str, str]:
        return self._parse_status(self._controlled(CMD_STATUS))

    def get_temp(self) -> dict[str, Any]:
        return self._parse_temp(self._controlled(CMD_TEMP))

    def get_progress(self) -> dict[str, Any]:
        return self._parse_progress(self._controlled(CMD_PROGRESS))

    def get_head_position(self) -> dict[str, str]:
        raw = self._controlled(CMD_HEAD)
        pos: dict[str, str] = {"_raw": raw.strip()}
        for axis in ("X", "Y", "Z"):
            match = re.search(rf"{axis}:(-?\d+(?:\.\d+)?)", raw)
            if match:
                pos[axis] = match.group(1)
        return pos

    def snapshot(self) -> dict[str, Any]:
        """Collect the fields the device dashboard needs in one TCP session."""

        def run(sock: socket.socket) -> dict[str, Any]:
            return {
                "host": self.address.ip,
                "port": self.address.port,
                "ok": True,
                "info": self._parse_info(self._exchange_on(sock, CMD_INFO)),
                "status": self._parse_status(self._exchange_on(sock, CMD_STATUS)),
                "temp": self._parse_temp(self._exchange_on(sock, CMD_TEMP)),
                "progress": self._parse_progress(self._exchange_on(sock, CMD_PROGRESS)),
                "head": None,
            }

        try:
            return self._with_control(run)
        except FlashforgeError as exc:
            return {
                "host": self.address.ip,
                "port": self.address.port,
                "ok": False,
                "errors": [str(exc)],
                "info": None,
                "status": None,
                "temp": None,
                "progress": None,
                "head": None,
            }

    def probe(self) -> dict[str, Any]:
        try:
            self._with_control(lambda _sock: None)
            return {"ok": True, "response": "Control Success"}
        except FlashforgeError as exc:
            return {"ok": False, "response": str(exc)}
