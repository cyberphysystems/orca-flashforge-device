"""Flashforge legacy TCP protocol (port 8899).

Commands match the unofficial Finder/Adventurer API used by
https://github.com/01F0/flashforge-finder-api and OrcaSlicer Flashforge print host.
"""

from __future__ import annotations

import re
import socket
import threading
from dataclasses import dataclass
from typing import Any


DEFAULT_PORT = 8899
BUFFER_SIZE = 4096
TIMEOUT_SECONDS = 5.0

CMD_CONTROL = "~M601 S1\r\n"
CMD_INFO = "~M115\r\n"
CMD_HEAD = "~M114\r\n"
CMD_TEMP = "~M105\r\n"
CMD_PROGRESS = "~M27\r\n"
CMD_STATUS = "~M119\r\n"
CMD_RELEASE = "~M602\r\n"


@dataclass
class PrinterAddress:
    ip: str
    port: int = DEFAULT_PORT


class FlashforgeError(RuntimeError):
    pass


class FlashforgeClient:
    """Thread-safe client that opens a short-lived TCP session per request."""

    def __init__(self, address: PrinterAddress, timeout: float = TIMEOUT_SECONDS) -> None:
        self.address = address
        self.timeout = timeout
        self._lock = threading.Lock()

    def _exchange(self, message: str) -> str:
        try:
            with socket.create_connection((self.address.ip, self.address.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(message.encode("ascii"))
                chunks: list[bytes] = []
                while True:
                    try:
                        chunk = sock.recv(BUFFER_SIZE)
                    except socket.timeout:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                    text = b"".join(chunks).decode("utf-8", errors="replace")
                    if "ok" in text.lower() or len(text) > 2048:
                        break
                return b"".join(chunks).decode("utf-8", errors="replace")
        except OSError as exc:
            raise FlashforgeError(f"Cannot reach {self.address.ip}:{self.address.port}: {exc}") from exc

    def _controlled(self, command: str) -> str:
        with self._lock:
            self._exchange(CMD_CONTROL)
            try:
                return self._exchange(command)
            finally:
                try:
                    self._exchange(CMD_RELEASE)
                except FlashforgeError:
                    pass

    def raw(self, command: str) -> str:
        return self._controlled(command if command.endswith("\r\n") else command + "\r\n")

    @staticmethod
    def _field(raw: str, field: str) -> str | None:
        # Match start-of-line labels only so "Status" does not hit "MachineStatus".
        match = re.search(rf"(?:^|\r?\n){re.escape(field)}: ?(.+?)(?:\r?\n|$)", raw)
        return match.group(1).strip() if match else None

    def get_info(self) -> dict[str, str]:
        raw = self._controlled(CMD_INFO)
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

    def get_status(self) -> dict[str, str]:
        raw = self._controlled(CMD_STATUS)
        status: dict[str, str] = {}
        for field in ("MachineStatus", "MoveMode", "Endstop", "Status", "CurrentFile", "LED"):
            value = self._field(raw, field)
            if value:
                status[field] = value
        status["_raw"] = raw.strip()
        return status

    def get_temp(self) -> dict[str, Any]:
        raw = self._controlled(CMD_TEMP)
        # Typical: T0:31/0 T1:0/0 B:24/0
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

    def get_progress(self) -> dict[str, Any]:
        raw = self._controlled(CMD_PROGRESS)
        match = re.search(r"(\d+)\s*/\s*(\d+)", raw)
        printed = int(match.group(1)) if match else 0
        total = int(match.group(2)) if match else 0
        # Adventurer 3 often reports "SD printing byte N/100" as percent, not bytes.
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

    def get_head_position(self) -> dict[str, str]:
        raw = self._controlled(CMD_HEAD)
        pos: dict[str, str] = {"_raw": raw.strip()}
        for axis in ("X", "Y", "Z"):
            match = re.search(rf"{axis}:(-?\d+(?:\.\d+)?)", raw)
            if match:
                pos[axis] = match.group(1)
        return pos

    def snapshot(self) -> dict[str, Any]:
        """Collect the fields the device dashboard needs in one call sequence."""
        errors: list[str] = []
        data: dict[str, Any] = {
            "host": self.address.ip,
            "port": self.address.port,
            "ok": True,
        }
        for key, fn in (
            ("info", self.get_info),
            ("status", self.get_status),
            ("temp", self.get_temp),
            ("progress", self.get_progress),
            ("head", self.get_head_position),
        ):
            try:
                data[key] = fn()
            except FlashforgeError as exc:
                errors.append(f"{key}: {exc}")
                data[key] = None
        if errors:
            data["ok"] = False
            data["errors"] = errors
        return data

    def probe(self) -> dict[str, Any]:
        with self._lock:
            raw = self._exchange(CMD_CONTROL)
        ok = "Control Success" in raw or "ok" in raw.lower() or "CMD M601" in raw
        return {"ok": ok, "response": raw.strip()}
