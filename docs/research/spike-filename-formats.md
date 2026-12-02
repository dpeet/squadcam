# Research Spike — Clip/Screenshot Filename & Timestamp Formats

Answers R2 (capture-time parsing) and R3 (timezone normalization) precondition: **is the filename timestamp local wall-clock with no offset?**

**Verdict: YES, confirmed for NVIDIA (the primary tool), via direct empirical evidence from the three real sample files in this repo** (`docs/reference/video_reference/Battlefield 6/`). Xbox Game Bar and Steam are corroborated by official/community docs only (LIKELY, not directly tested) — see the empirical-check checklist at the end.

Confidence key: **CONFIRMED** = verified against the local sample files or by running `ffprobe`/`stat` in this session. **LIKELY** = official docs or consistent community reports, not directly tested. **NEEDS-EMPIRICAL-CHECK** = unverified, must be confirmed on the actual capture PCs.

---

## 1. Ground truth: what the local sample files actually show

Ran `stat` and `ffprobe -show_format -show_streams` against the three real files in `docs/reference/video_reference/Battlefield 6/`:

| File | Filename local time | Container `creation_time` (UTC, from `ffprobe`) | Implied offset |
|---|---|---|---|
| `Battlefield 6 2026.08.18 - 21.17.03.10.DVR.mp4` | 2026-08-18 21:17:03.10 | `2026-08-19T04:17:03.000000Z` | local + 7h00m00s = UTC, exact |
| `Battlefield 6 2026.08.18 - 21.22.04.11.DVR.mp4` | 2026-08-18 21:22:04.11 | `2026-08-19T04:22:05.000000Z` | local + 7h00m00s = UTC, off by +1s |
| `Battlefield 6 Screenshot 2026.08.17 - 21.10.09.74.jxr` | 2026-08-17 21:10:09.74 | n/a — JXR carries no container timestamp; `exiftool` not installed in this environment to check XMP/EXIF | — |

**CONFIRMED:** the +7h offset matches PDT (UTC−7, US Pacific under DST) — consistent with `PRD.md`'s note "Devon → PT". This directly confirms the filename encodes **local wall-clock time with no offset embedded in the string**, and that the *container's* `creation_time` is genuinely UTC (correctly converted from local), not local-time-mislabeled-as-UTC. This is the single most load-bearing finding of this spike: R3's assumption is correct for NVIDIA captures, checked against real bytes, not documentation.

**Caveat:** file mtime/ctime on these sample files (`2026-08-21 14:08:xx`) reflect when they were copied into this git repo, not real capture time — useless as a signal here, but this is exactly why R2 must parse the filename/container and not rely on filesystem times in production either (Resilio sync will similarly rewrite mtimes on transfer).

---

## 2. Per-tool filename grammar

### 2a. NVIDIA app / GeForce Experience — PRIMARY tool

**Video clips (Instant Replay `Alt+F10` and manual record `Alt+F9`):**

```
regex:  ^(?P<game>.+?) (?P<date>\d{4}\.\d{2}\.\d{2}) - (?P<time>\d{2}\.\d{2}\.\d{2})\.(?P<counter>\d+)(?P<dvr>\.DVR)?\.mp4$
```

| Field | Example | Meaning | Confidence |
|---|---|---|---|
| `game` | `Battlefield 6` | Literal game/app name as NVIDIA Share/the NVIDIA app knows it (from the process it hooked, or the destination sub-folder name) — not necessarily the game's Steam title | CONFIRMED (matches sample) |
| `date` | `2026.08.18` | `YYYY.MM.DD`, **local wall-clock date**, no offset | CONFIRMED |
| `time` | `21.17.03` | `HH.MM.SS`, 24h, **local wall-clock**, no offset | CONFIRMED |
| `counter` (trailing `.10`/`.11`) | `10`, `11` | **A sequential index NVIDIA Share appends after the timestamp, NOT centiseconds/frames.** Third-party tool [`NvidiaInstantRename`](https://github.com/rebane2001/NvidiaInstantRename) documents this token (`{i}/{index}`) explicitly as "index number set by Nvidia Share after the date and time." Our two video samples (`10`, `11`) are consecutive for two clips saved ~5 minutes apart in the same session — consistent with an incrementing per-session/per-day counter, and very unlikely to be centiseconds landing on consecutive values by chance. The screenshot sample has counter `74` on a *different day* — consistent with the counter resetting or continuing per session/day, not being a sub-second time component. | LIKELY (third-party doc + consistent with sample pattern, not NVIDIA's own docs) |
| `.DVR` | present | Appears to be conditional — same third-party tool documents a `{dvr}` token described as "only present if recording is DVR" — i.e. present for Instant Replay buffer saves, and likely absent (bare `.mp4`) for a plain Alt+F9 manual start/stop recording. **Both confirmed samples are `.DVR.mp4`**, both plausibly Instant Replay (Alt+F10) saves given the game/PRD context. | LIKELY for the presence/absence rule; CONFIRMED that `.DVR.` is literal and present on Instant Replay saves |

**Still screenshots (`Alt+F1` manual, or the game's own capture key routed through NVIDIA):**

```
regex:  ^(?P<game>.+?) Screenshot (?P<date>\d{4}\.\d{2}\.\d{2}) - (?P<time>\d{2}\.\d{2}\.\d{2})\.(?P<counter>\d+)\.(?P<ext>jxr|png)$
```

- `Screenshot` is a **literal token**, always present for stills — CONFIRMED from the sample (`Battlefield 6 Screenshot 2026.08.17 - 21.10.09.74.jxr`).
- Extension is `.jxr` for HDR captures, `.png` for SDR — CONFIRMED for `.jxr` from the sample; `.png` corroborated by `Save-and-screenshot-locations.md` (LIKELY).
- Same date/time/counter semantics as video.

**Timezone semantics:** local wall-clock, no offset in filename — **CONFIRMED** (see §1).

### 2b. Xbox Game Bar

```
regex (video, current Windows 11):  ^(?P<game>.+) (?P<date>\d{4}-\d{2}-\d{2}) (?P<time>\d{2}-\d{2}-\d{2})\.mp4$
regex (screenshot, current):        ^(?P<game>.+)_(?P<date>\d{2}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})\.png$
```

- Folder: `%USERPROFILE%\Videos\Captures\` for both clips and screenshots — LIKELY (Microsoft Support docs + community, not independently tested here).
- The exact separator/date-order has **changed across Windows/Game Bar versions** — a Microsoft Q&A thread and community reports describe an older screenshot format `{game name}-{DD-mm-YY}-{timestamp}` (hyphens, short month) that changed to `{game name}_{DD-MM-YY}_{timestamp}` (underscores, numeric month), and note explicitly that **video filenames did not change** when screenshots did — meaning video and screenshot filename grammars are NOT the same pattern and must be parsed separately. I could not find an official, version-pinned grammar spec from Microsoft, nor a real captured example filename with an exact separator/field-order for the currently-installed Game Bar version on the clan's PCs.
- **Timezone semantics:** LIKELY local wall-clock, no offset — consistent with every other Windows-native "Captures" naming scheme and with no evidence anywhere of a UTC option — but this is inference, not a confirmed sample.
- Confidence: **NEEDS-EMPIRICAL-CHECK** for the exact current-version regex; tz assumption is LIKELY.

### 2c. Steam overlay (`F12` screenshots)

```
regex:  ^(?P<datetime>\d{14})_(?P<n>\d+)\.jpg$
        # datetime = YYYYMMDDHHMMSS
```

- Folder: `Steam\userdata\<SteamID3>\760\remote\<appid>\screenshots\` — **CONFIRMED** from `Save-and-screenshot-locations.md`, with the real example `20260716184415_1.jpg`.
- `_N` suffix is a same-second disambiguator ("1" for the first screenshot that second, "2" for the second, etc.), not a frame/centisecond field — LIKELY, consistent community reports across multiple guide sites.
- **Timezone semantics:** LIKELY local wall-clock, no offset — Steam community guides consistently describe this as local capture time; Steam has no documented UTC screenshot mode.
- Steam only produces stills, not video, via its own overlay (F12 is bound to screenshot; there is no Steam-native game-capture DVR format in play here).

---

## 3. Tool disambiguation — decision procedure

Given only a file, determine its source tool in this order:

1. **Path check first.** `...\Steam\userdata\<id>\760\remote\<appid>\screenshots\...` → Steam overlay, no further check needed (CONFIRMED path pattern). `...\Videos\Captures\...` → Xbox Game Bar (LIKELY path, per Microsoft docs). Anything else (e.g. `D:\QuickTransfer\Game Captures\<Game>\...` on this clan's setup, or `%USERPROFILE%\Videos\<Game Name>\` by NVIDIA default) → NVIDIA app, since it's the only tool with a user-configurable destination folder.
2. **Extension as a tiebreaker / fallback if path is ambiguous** (e.g. a user manually consolidated folders):
   - `.jpg` + all-digit `YYYYMMDDHHMMSS_N` stem → Steam.
   - `.mp4` + literal `.DVR.mp4` suffix, or filename starting with `<Game> YYYY.MM.DD - HH.MM.SS` → NVIDIA video.
   - `.jxr` or `.png` with literal ` Screenshot ` token and the NVIDIA date/time grammar → NVIDIA still.
   - `.mp4` without `.DVR` and without the NVIDIA date-dot grammar → likely Xbox Game Bar video (needs the version-specific regex from §2b, NEEDS-EMPIRICAL-CHECK) or an NVIDIA Alt+F9 manual recording (also lacks `.DVR`) — **this is the one real ambiguity**: a bare `<Game> YYYY.MM.DD - HH.MM.SS.NN.mp4` (no `.DVR`) is NVIDIA manual record; anything not matching that dot-grammar at all is Game Bar.
3. **Fallback: regex-match the filename stem against all three grammars** in the parser, in the order NVIDIA → Steam → Xbox Game Bar (most-specific/most-confirmed first), and fall back to container/mtime parsing (§5) only if none match.

---

## 4. DST hazard

The clan spans PT (Devon) and ET (Sam), both US zones observing DST, and every filename is naive local wall-clock with no offset — so converting to UTC requires knowing which UTC offset was in effect *for that user, on that date*, not just "PT" or "ET" as a fixed offset.

- **2026 US DST dates:** spring-forward Sun 2026-03-08 02:00 local → 03:00 local (the hour **02:00–02:59 does not exist** that day); fall-back Sun 2026-11-01 02:00 local → 01:00 local (the hour **01:00–01:59 occurs twice** that day).
- **Gap (spring-forward):** a filename timestamp that falls in the nonexistent 02:00–02:59 window on 2026-03-08 cannot be a real local time — if the parser ever sees one, it's a bug elsewhere (clock skew, bad manual filename edit) and should be flagged, not silently normalized.
- **Fold (fall-back):** a filename timestamp in 01:00–01:59 on 2026-11-01 is genuinely ambiguous — could be pre- or post-transition, i.e. UTC−7 or UTC−8 for PT. Recommend: use each user's IANA zone (`America/Los_Angeles`, `America/New_York`) with a DST-aware library (Python `zoneinfo`) rather than a hardcoded fixed offset, and default ambiguous folds to the **first (pre-transition, DST-active) occurrence** — clips are typically ingested same-day/same-session, so the earlier interpretation is the correct default; a same-moment co-op correlation (R8) that looks wrong by exactly 1 hour is the tell that a fold was misresolved and needs the explicit "second occurrence" flag.
- Use each user's timezone from R1's per-source-user attribution (already the plan per R3) — never a single clan-wide zone, since Devon (PT) and Sam (ET) cross DST boundaries at the same UTC instant but different local labels.

---

## 5. Fallbacks when the filename can't be parsed

Recommended parse-order: **filename grammar → container `creation_time` (video only) → file mtime**, because:

1. **Filename** is the most precise (down to the second, plus the NVIDIA counter) and is what R2 already targets. Use it whenever any of the §2 regexes match.
2. **Container `creation_time`** (via `ffprobe -show_format`) — **CONFIRMED for NVIDIA `.DVR.mp4`: genuinely UTC**, matching filename-local + the correct PT DST offset to within ~1 second (see §1's exact numbers; the 1-second slop on the second sample is most likely encoder/mux finalization lag, not a timezone bug). This makes it a **strong fallback specifically for NVIDIA video files** — if the filename is ever unparseable (renamed, truncated) but the container is intact, `creation_time` needs no timezone conversion at all, just a straight UTC read. **Xbox Game Bar's `creation_time` semantics are NOT verified** — Windows' native capture pipeline (MF/WMF) has historically had cases of writing local time into fields nominally spec'd as UTC; do not assume it behaves like NVIDIA's until checked (§6). JXR/PNG screenshots carry no equivalent container field (or none checked in this environment — no `exiftool` available to verify EXIF/XMP); Steam `.jpg` screenshots may carry ordinary JPEG EXIF `DateTimeOriginal` (no timezone field, would be local) but was not verified here either.
3. **File mtime** is the last resort — least reliable, since Resilio Sync (the transport substrate per R1) and any repo/staging copy step will rewrite mtimes to transfer time, not capture time (exactly what we saw with the sample files in §1: mtime = 2026-08-21, when they were copied into this repo, weeks after the claimed capture dates). Only use mtime if both filename and container parsing fail, and flag such clips for manual review rather than trusting mtime silently.

---

## 6. What must be verified empirically on the actual capture PCs

Everything below cannot be confirmed from this workstation — no access to the clan's gaming PCs. Ranked by how load-bearing each is for R2/R3:

1. **Xbox Game Bar exact current filename grammar** — on each clan PC, record one clip (`Win+Alt+R`) and one screenshot (`Win+Alt+PrtScn`) in any game, and report the exact resulting filenames verbatim (including separators/date order) from `%USERPROFILE%\Videos\Captures\`. Docs and community reports disagree across Windows/Game Bar versions and could not be pinned down from this environment — this is the single biggest unverified per-tool gap in this spike, since Xbox Game Bar is tool #2 in scope.
2. **Xbox Game Bar `creation_time` semantics** — run `ffprobe -v quiet -show_format <that new clip>.mp4` on the same file and compare its `creation_time` against the known local capture wall-clock, the same way §1 did for NVIDIA — confirms/refutes whether the NVIDIA-observed "container time is genuine UTC" behavior generalizes to Windows' own capture pipeline, or whether Game Bar mislabels local time as UTC (a known failure mode in some Windows Media Foundation-based tools).
3. **NVIDIA manual-record (`Alt+F9`) filename** — confirm whether a manually toggled recording actually omits `.DVR` in the filename (as the third-party tool's `{dvr}` token implies) versus Instant Replay's `Alt+F10` save, which both confirmed samples appear to be. This resolves the one real disambiguation gap in §3 step 2.
4. **NVIDIA counter semantics and reset boundary** — take 2-3 rapid consecutive Alt+F1/Alt+F10 captures and confirm the trailing number increments by exactly 1 each time and note whether it resets daily, per game-session, or never, to lock down §2a's LIKELY claim to CONFIRMED.
5. **Per-game quirks** — specifically check whether Sea of Thieves' or Halo: Campaign Evolved's own in-game capture/social systems (both are Xbox-ecosystem titles; Halo's docs explicitly steer players toward its own in-game social/invite UI over external overlays) write their own capture files anywhere outside the three tools already covered, and whether either game's Xbox Play Anywhere integration silently uploads clips to Xbox network storage with a different local filename (or none at all, if cloud-only).
6. **JXR/PNG/JPG embedded metadata** — install `exiftool` (not present in this environment) and check whether NVIDIA's `.jxr`/`.png` stills and Steam's `.jpg` screenshots carry any EXIF/XMP timestamp field usable as a second fallback ahead of mtime, the way `ffprobe`'s `creation_time` serves video.

---

## Sources

- Local, primary (ground truth): `docs/reference/video_reference/Save-and-screenshot-locations.md`; `docs/reference/video_reference/Battlefield 6/*` (three real sample files, inspected directly with `stat` and `ffprobe` in this session); `docs/manifest/PRD.md` (R2/R3).
- [NvidiaInstantRename README](https://github.com/rebane2001/NvidiaInstantRename) — third-party tool documenting the NVIDIA filename token grammar, including the `{index}` and `{dvr}` tokens.
- [Game Bar Captures File Naming conventions — Microsoft Q&A](https://learn.microsoft.com/en-us/answers/questions/4299624/game-bar-captures-file-naming-conventions) — documents the screenshot naming format change and confirms video naming stayed separate/unchanged, but does not give a full current video-filename grammar.
- Steam Community guides (multiple, consistent) on screenshot filename format `YYYYMMDDHHMMSS_N.jpg`, local time.
- QuickTime/MP4 spec note (via community discussion) that `creation_time`/`CreateDate` is nominally UTC per spec, but "many cameras still record local time... not UTC" in practice — the reason §1's direct empirical check on NVIDIA's real output (rather than trusting the spec) mattered.
