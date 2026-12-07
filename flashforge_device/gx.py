"""Build Flashforge .gx (xgcode 1.0) from OrcaSlicer G-code.

Used so Adventurer firmware can show print progress / thumbnail.
Layout: 58-byte header + 80x60 BMP (14454 bytes) + G-code.
"""

from __future__ import annotations

import argparse
import base64
import re
import struct
from io import BytesIO
from pathlib import Path

HEADER_SIZE = 58
BMP_SIZE = 14454
GCODE_OFFSET = 14512
THUMB_W = 80
THUMB_H = 60


def parse_time_seconds(text: str) -> int:
    total = 0
    for amount, unit in re.findall(r"(\d+)\s*([hms])", text, flags=re.I):
        n = int(amount)
        u = unit.lower()
        if u == "h":
            total += n * 3600
        elif u == "m":
            total += n * 60
        else:
            total += n
    return total


def parse_metadata(gcode: str) -> dict:
    meta = {
        "print_time": 1,
        "filament": 0,
        "filament_left": 0,
        "multi": 0,
        "layer_um": 200,
        "shells": 2,
        "speed": 60,
        "bed": 0,
        "nozzle": 0,
        "nozzle_left": 0,
    }
    for line in gcode.splitlines():
        s = line.strip()
        if s.startswith("; estimated printing time (normal mode) =") or s.startswith("; estimated printing time ="):
            meta["print_time"] = max(1, parse_time_seconds(s.split("=", 1)[-1]))
        elif s.startswith("; filament used [mm] ="):
            parts = [p.strip() for p in s.split("=", 1)[-1].split(",")]
            meta["filament"] = int(float(parts[0]))
            if len(parts) > 1:
                meta["filament_left"] = int(float(parts[1]))
                meta["multi"] = 0x0B
        elif s.startswith("; layer_height ="):
            meta["layer_um"] = int(round(float(s.split("=", 1)[-1]) * 1000))
        elif s.startswith("; wall_loops =") or s.startswith("; wall_line_count ="):
            meta["shells"] = int(float(s.split("=", 1)[-1]))
        elif s.startswith("; outer_wall_speed =") or s.startswith("; perimeter_speed ="):
            meta["speed"] = int(round(float(s.split("=", 1)[-1])))
        elif s.startswith("; first_layer_bed_temperature =") or s.startswith("; bed_temperature ="):
            meta["bed"] = int(float(s.split("=", 1)[-1]))
        elif s.startswith("; nozzle_temperature =") or s.startswith("; first_layer_temperature ="):
            meta["nozzle"] = int(float(s.split("=", 1)[-1]))
    return meta


def blank_bmp() -> bytes:
    header = bytearray(54)
    header[0:2] = b"BM"
    struct.pack_into("<I", header, 2, BMP_SIZE)
    struct.pack_into("<I", header, 10, 54)
    struct.pack_into("<I", header, 14, 40)
    struct.pack_into("<ii", header, 18, THUMB_W, THUMB_H)
    struct.pack_into("<HH", header, 26, 1, 24)
    struct.pack_into("<I", header, 34, THUMB_W * THUMB_H * 3)
    struct.pack_into("<II", header, 38, 4724, 4724)
    # Black background matches FlashPrint previews.
    return bytes(header) + (b"\x00" * (THUMB_W * THUMB_H * 3))


def extract_thumbnail_bmp(gcode: str) -> bytes:
    best = ""
    best_score = -10_000
    current = []
    in_thumb = False
    tw = th = 0
    try:
        from PIL import Image
    except ImportError:
        return blank_bmp()

    def flush():
        nonlocal best, best_score, current, tw, th, in_thumb
        if current:
            score = -(abs(tw - THUMB_W) + abs(th - THUMB_H)) if tw and th else 0
            blob = "".join(current)
            if score > best_score:
                best_score = score
                best = blob
        current = []
        tw = th = 0
        in_thumb = False

    for line in gcode.splitlines():
        if "thumbnail begin" in line:
            flush()
            in_thumb = True
            m = re.search(r"(\d+)\s*x\s*(\d+)", line, flags=re.I)
            if m:
                tw, th = int(m.group(1)), int(m.group(2))
            continue
        if "thumbnail end" in line:
            flush()
            continue
        if in_thumb:
            current.append(line.lstrip("; ").strip())
    flush()

    if not best:
        return blank_bmp()
    try:
        png = base64.b64decode(best)
        # Firmware preview is effectively grayscale (R=G=B), black background.
        img = Image.open(BytesIO(png)).convert("L").resize((THUMB_W, THUMB_H))
        pixels = bytearray()
        for y in range(THUMB_H - 1, -1, -1):  # BMP bottom-up
            for x in range(THUMB_W):
                v = img.getpixel((x, y))
                pixels.extend((v, v, v))  # BGR identical
        return blank_bmp()[:54] + bytes(pixels)
    except Exception:
        return blank_bmp()


def strip_embedded_thumbnails(gcode: str) -> str:
    """Drop base64 thumbnail comments so real G-code appears early in the .gx body."""
    out: list[str] = []
    in_thumb = False
    for line in gcode.splitlines(keepends=True):
        bare = line.strip("\r\n")
        if "thumbnail begin" in bare:
            in_thumb = True
            continue
        if "thumbnail end" in bare:
            in_thumb = False
            continue
        if in_thumb:
            continue
        out.append(line)
    return "".join(out)


def build_gx(gcode: str) -> bytes:
    if gcode.startswith("xgcode 1.0"):
        return gcode.encode("latin-1", errors="ignore")
    meta = parse_metadata(gcode)
    bmp = extract_thumbnail_bmp(gcode)
    if len(bmp) != BMP_SIZE:
        bmp = blank_bmp()
    body = strip_embedded_thumbnails(gcode)
    header = b"xgcode 1.0\n\0"
    header += struct.pack("<4i", 0, HEADER_SIZE, GCODE_OFFSET, GCODE_OFFSET)
    header += struct.pack(
        "<iiih",
        meta["print_time"],
        meta["filament"],
        meta["filament_left"],
        meta["multi"],
    )
    header += struct.pack(
        "<8h",
        meta["layer_um"],
        0,
        meta["shells"],
        meta["speed"],
        meta["bed"],
        meta["nozzle"],
        meta["nozzle_left"],
        1,
    )
    assert len(header) == HEADER_SIZE, len(header)
    return header + bmp + body.encode("latin-1", errors="ignore")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Convert Orca G-code to Flashforge .gx")
    p.add_argument("input", type=Path)
    p.add_argument("-o", "--output", type=Path, help="Output .gx path (default: replace suffix)")
    args = p.parse_args(argv)
    gcode = args.input.read_text(encoding="utf-8", errors="ignore")
    out = args.output or args.input.with_suffix(".gx")
    out.write_bytes(build_gx(gcode))
    print(f"Wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
