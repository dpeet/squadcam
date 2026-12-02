# AGENTS.md — Game Captures

Staging folder for game screenshots and video clips pulled off a Windows PC (NVIDIA app / GeForce Experience captures, Steam overlay shots, Xbox Game Bar DVR clips) and worked on here. Each game gets its own subfolder (`Battlefield 6/`, `Ghost of Tsushima Directors Cut/`, …). The reusable docs and scripts live at the **top level** — this file indexes them. Read the relevant doc before running its script.

## Tools

Two `uv run`-able Python scripts, each taking **a file or a folder** (superseding the old per-platform PowerShell/`.command`/`.sh` scripts, now in `_legacy/`). Deps are declared inline (PEP 723); `uv` fetches them on first run — no install step.

- `jxr_to_sdr.py` — HDR `.jxr` screenshots → SDR `.png`/`.jpg`. Cross-platform (decodes via `imagecodecs`, tone-maps in `numpy`, writes with `Pillow`). `uv run jxr_to_sdr.py <file|folder> [--jpg] [-r] [--percentile P]`. Skips already-converted files.
- `reencode_video.py` — HDR video clips → SDR H.265 at a target size (default ~15 MB, software 2-pass, for upload caps). Auto-detects HDR from the source `color_transfer` (tonemaps PQ/HLG, scales SDR untouched). Needs `ffmpeg`/`ffprobe` on `PATH`. `uv run reencode_video.py <file|folder> [--target-mb N] [--height H] [--hardware] [-r] [--no-tonemap]`. `--hardware` uses a platform HEVC encoder (VideoToolbox/NVENC/QSV/AMF) — faster, size approximate. Load the `ffmpeg-recipes` skill before editing it.

## Docs

- [Save-and-screenshot-locations.md](Save-and-screenshot-locations.md) — where Steam/NVIDIA/Xbox put screenshots and save games on the source PC, with the general per-game patterns (PCGamingWiki, SteamID3 vs SteamID64, appid lookup). Start here when hunting for a game's captures or saves.
- [HDR-JXR-to-SDR.md](HDR-JXR-to-SDR.md) — the full HDR→SDR reference for both `jxr_to_sdr.py` (screenshots: source format, the 99.95th-percentile + extended-Reinhard tone-map, why ffmpeg/Pillow/ImageMagick can't do it, `hdrfix` as an alternative) and `reencode_video.py` (video: bitrate math, tonemap filter). Read before running either script.

## `_legacy/`

Superseded scripts and their docs, kept for reference (not deleted — this isn't a git repo): the Windows PowerShell converter (`Convert-JxrToSdr.ps1`), the macOS `hdrfix` drop-ins (`convert_hdr_screenshots.command`, plus the Witcher `.jpg` variant), the old bash reencoder (`reencode_to_15mb.sh`), and the two original HDR docs. Everything they did is now covered by the two Python tools above.
