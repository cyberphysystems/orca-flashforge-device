# orca-flashforge-device

Local **Flashforge device UI** for [OrcaSlicer](https://github.com/SoftFever/OrcaSlicer)’s Device tab.

Addresses [OrcaSlicer#6106](https://github.com/SoftFever/OrcaSlicer/issues/6106): stock Flashforge firmware has no management web UI, so Orca’s Device tab shows connection refused when it loads `http://print_host`.

This bridge talks the legacy Flashforge TCP protocol on port **8899** and serves a small dashboard on **http://127.0.0.1:7788** that you point Orca’s **Device UI** at.

Works with Adventurer 3 / 4 / Finder-family printers (same protocol as [flashforge-finder-api](https://github.com/01F0/flashforge-finder-api)). Optional camera stream (`:8080`) is shown when available (e.g. AD5M Pro).

## Quick start

```bash
python -m flashforge_device --host 192.168.88.208
```

Then in OrcaSlicer → Physical Printer:

| Field | Value |
| --- | --- |
| Host Type | Flashforge |
| Hostname / IP | `192.168.88.208` (upload / control) |
| Device UI | `http://127.0.0.1:7788` |

Leave the bridge running while you use the Device tab.

## API

| Path | Description |
| --- | --- |
| `/` | Device dashboard |
| `/api/snapshot` | Combined info / status / temp / progress / camera |
| `/api/info` | `~M115` |
| `/api/status` | `~M119` |
| `/api/temp` | `~M105` |
| `/api/progress` | `~M27` |
| `/api/probe` | Control handshake `~M601 S1` |

## Progress / thumbnails

Adventurer firmware only tracks print progress when the job is a **`.gx`** file (xgcode header with estimated print time + 80×60 BMP). Plain `.gcode` uploads stay at `M27` `0/100` on the device and in this UI.

Convert a sliced Orca file:

```bash
python -m flashforge_device.gx sliced.gcode -o sliced.gx
```

The linked OrcaSlicer PR wraps uploads to `.gx` automatically (including embedded thumbnails).

## Upload helper

```bash
python -m flashforge_device.upload sliced.gx --host 192.168.88.208
python -m flashforge_device.upload sliced.gx --host 192.168.88.208 --start
```

Matches FlashPrint on Adventurer 3: `M601 → M28 → ~64 KiB writes → ~0.5 s → M29` (and `M23` only with `--start`).

## Upstream

OrcaSlicer PR (embedded Device UI + GX upload wrap): https://github.com/OrcaSlicer/OrcaSlicer/pull/18195

Once that merges, Orca serves the Device tab itself and you no longer need this bridge for day-to-day use. Until then, set **Device UI** to `http://127.0.0.1:7788`.
