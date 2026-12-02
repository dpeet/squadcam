"""Speech-to-text context for detection (3.3 / D10): Parakeet ASR on the DGX.

Feeds the detector a WEAK signal — what players said over voice chat — as one
more input to the VLM verdict (`detect.build_messages` appends it as "players
said…"). Voice chat is mixed into the game audio; it's often unrelated banter or
silence, so the transcript NEVER triggers a verdict on its own — it only nudges
the model. Detection runs identically with ASR off; the transcript is additive.

The service is `parakeet-asr` (nvidia/parakeet-tdt-0.6b-v3) standing on the DGX —
a FastAPI app whose `POST /transcribe_upload` takes a multipart file upload and
returns `{"segments": [{start, end, text}], "words": [...], "text": "<full>"}`.
A speech-free clip returns `{"segments": [], "text": ""}` with HTTP 200 — a
normal, valid result, not an error. We upload the web rendition's first audio
track, stream-copied out to an .m4a (`_upload_body`; the whole mp4 when that
fails), and the service decodes it in-container; the backend runs on the server, the
service in a container on the DGX, so there is no server-visible path to hand it —
hence the upload endpoint, not the sibling path-based `/transcribe`.

Like covers.py and detect.call_vlm: stdlib `urllib` only, and DEGRADES on every
failure (disabled, unconfigured, missing rendition, service down, timeout, bad
body, or empty speech) -> returns None, logs, NEVER raises. A caller's `diag`
tells a failed call from a silent clip (`asr_error` + `asr_error_detail`), since
both return None.

INERT unless `SQUADCAM_ASR_ENABLED` and `SQUADCAM_ASR_BASE_URL` are both set (`asr_configured`).
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import health
from .config import Settings
from .dgx_http import dgx_request
from .errors import describe, describe_exit, summarize

log = logging.getLogger("squadcam.asr")

_inert_logged = False


def _log_inert_once() -> None:
    global _inert_logged
    if not _inert_logged:
        log.info("ASR INERT — SQUADCAM_ASR_ENABLED / SQUADCAM_ASR_BASE_URL not both set; no-op")
        _inert_logged = True


def _asr_error_kind(exc: BaseException) -> str:
    """The short kind for a failed ASR call. HTTPError first: it subclasses URLError."""
    if isinstance(exc, urllib.error.HTTPError):
        return "asr_http_error"
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return "asr_timeout"
    return "asr_unreachable"


def _post_multipart(
    url: str, field: str, filename: str, data: bytes, content_type: str, timeout: float,
    diag: dict,
) -> dict | None:
    """POST a single file as multipart/form-data via stdlib urllib.

    urllib has no multipart helper, so build the body by hand (validated
    byte-for-byte against the live service). Returns the parsed JSON dict, or
    None on any transport/HTTP/parse error — the degrade path, recorded in `diag`.
    """
    boundary = uuid.uuid4().hex
    preamble = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode()
    body = preamble + data + f"\r\n--{boundary}--\r\n".encode()
    req = dgx_request(
        url,
        "asr",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("asr: request to %s failed (%s) — degrading", url, exc)
        diag.update(asr_error=_asr_error_kind(exc), asr_error_detail=describe(exc))
        return None
    except json.JSONDecodeError as exc:
        log.warning("asr: response was not JSON (%s) — degrading", exc)
        diag.update(asr_error="asr_bad_body", asr_error_detail=describe(exc))
        return None


def _clock(t: float) -> str:
    """Seconds as m:ss.s (72.04 -> "1:12.0"). Rounded to tenths first so 59.96
    becomes "1:00.0", not "0:60.0"."""
    t = round(t, 1)
    minutes = int(t // 60)
    return f"{minutes}:{t - minutes * 60:04.1f}"


def _timed_segment(seg: object) -> tuple[float, float, str] | None:
    """(start, end, text) for a segment with finite numeric times and non-blank
    text, else None."""
    if not isinstance(seg, dict):
        return None
    times = []
    for t in (seg.get("start"), seg.get("end")):
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t):
            return None
        times.append(float(t))
    text = seg.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    return times[0], times[1], text.strip()


def format_transcript(body: object) -> str:
    """Render the ASR response as the transcript string the prompt carries.

    Timed segments win: one `[m:ss.s–m:ss.s] text` line per segment, so the
    model (and an owner's "the line at 0:12") can tell WHEN a line was said.
    A segment without finite times or text is dropped. With no usable timed
    segment, fall back to the service's top-level `text`, else the segment
    texts joined. Returns "" for a speech-free clip (`{"segments": [], "text":
    ""}`) or any unexpected shape — the caller treats "" as "no transcript".
    """
    if not isinstance(body, dict):
        return ""
    segments = body.get("segments")
    if isinstance(segments, list):
        timed = [t for t in (_timed_segment(s) for s in segments) if t is not None]
        if timed:
            return "\n".join(f"[{_clock(a)}–{_clock(b)}] {text}" for a, b, text in timed)
    text = body.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()
    if isinstance(segments, list):
        parts = [
            s["text"].strip()
            for s in segments
            if isinstance(s, dict) and isinstance(s.get("text"), str) and s["text"].strip()
        ]
        return " ".join(parts).strip()
    return ""


def _is_transcript_body(body: object) -> bool:
    """The service's shape: a dict with a `segments` list or a `text` string (a
    silent clip is `{"segments": [], "text": ""}`)."""
    return isinstance(body, dict) and (
        isinstance(body.get("segments"), list) or isinstance(body.get("text"), str)
    )


# A stream copy of one audio track finishes in well under a second; the bound is there
# because this runs on the worker's single thread.
_EXTRACT_TIMEOUT_S = 60


def _upload_body(rendition: Path, diag: dict) -> tuple[str, bytes, str]:
    """(filename, bytes, content type) to upload: the rendition's first audio track (the
    default one, the mix when there is a mic) stream-copied to an .m4a, because the
    service only needs the audio and the video was 98 % of the upload: 314's 16.6 MB mp4
    is a 348 KB .m4a, and 311's call took 8.1 -> 1.2 s with the transcript identical
    (the server -> DGX, 2026-10-16). When extraction fails (an audio-less rendition included)
    it is the whole mp4, as before, with `diag["asr_upload"] = "mp4_fallback"` and
    `diag["asr_upload_detail"]` (`describe_exit` / `describe`, or `{"reason": "empty_output"}`)."""
    try:
        with tempfile.TemporaryDirectory(prefix="kf-asr-") as tmp:
            out = Path(tmp) / f"{rendition.stem}.m4a"
            run = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(rendition),
                 "-map", "0:a:0?", "-vn", "-c", "copy", str(out)],
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=_EXTRACT_TIMEOUT_S, check=False,
            )
            if run.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                return out.name, out.read_bytes(), "audio/mp4"
            detail = (
                describe_exit(run)
                if run.returncode != 0
                else {"reason": "empty_output"}
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        detail = describe(exc)
    log.warning("transcribe: extracting the audio of %s failed (%s); uploading the mp4",
                rendition.name, summarize(detail) or detail.get("reason", "unknown"))
    diag["asr_upload"] = "mp4_fallback"
    diag["asr_upload_detail"] = detail
    return rendition.name, rendition.read_bytes(), "video/mp4"


def _transcribe(rendition: Path, settings: Settings, diag: dict) -> str | None:
    if not rendition.is_file():
        log.warning("transcribe: no rendition at %s", rendition)
        diag["asr_error"] = "asr_no_rendition"
        return None
    base = (settings.asr_base_url or "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        log.warning("transcribe: SQUADCAM_ASR_BASE_URL not an http(s) URL — degrading")
        diag["asr_error"] = "asr_bad_url"
        return None
    url = f"{base}/transcribe_upload"
    name, data, content_type = _upload_body(rendition, diag)
    body = _post_multipart(url, "file", name, data, content_type, settings.asr_timeout_s, diag)
    if body is None:
        return None
    if not _is_transcript_body(body):
        # Parsed JSON but not a transcript: a failed call, not a silent clip.
        log.warning("asr: response had no segments/text (%s) — degrading", type(body).__name__)
        diag["asr_error"] = "asr_bad_body"
        return None
    text = format_transcript(body)
    if not text:
        # No speech is a normal, valid result (many clips are silent/banter),
        # not an error — nothing to feed the prompt, so degrade to None.
        log.info("transcribe: no speech in %s", rendition.name)
        return None
    log.info("transcribe: %d chars from %s", len(text), rendition.name)
    return text


def transcribe(rendition: Path, settings: Settings, *, diag: dict | None = None) -> str | None:
    """Transcribe a clip's speech to the prompt's transcript string (timed lines
    when the service returns segment times, see `format_transcript`), or None.

    None on every non-happy path — ASR disabled/unconfigured, missing rendition,
    service down/timeout, malformed body, or no speech. NEVER raises: it runs
    inside detect_clip's flow, so a bug here must degrade to "no transcript"
    rather than sink the whole detection.

    `diag` receives `asr_error` (a short kind: `asr_unreachable`, `asr_timeout`,
    `asr_http_error`, `asr_bad_body`, `asr_no_rendition`, `asr_bad_url`,
    `asr_exception`) and, when an exception caused it, `asr_error_detail`
    (errors.describe) — on a failed call only, so a silent clip or ASR being off
    has no `asr_error`. That is what tells the two apart in `detection_json`. It also
    gets `asr_upload: "mp4_fallback"` and `asr_upload_detail` (`describe_exit` /
    `describe` or `{"reason": "empty_output"}`) when the audio couldn't be extracted
    and the whole rendition was uploaded instead (`_upload_body`), failed call or not.
    """
    if not settings.asr_configured:
        _log_inert_once()
        return None
    sink: dict = {}
    try:
        return _transcribe(rendition, settings, sink)
    except Exception as exc:
        log.warning("transcribe: unexpected failure on %s — degrading", rendition, exc_info=True)
        sink.update(asr_error="asr_exception", asr_error_detail=describe(exc))
        return None
    finally:
        if diag is not None:
            diag.update(sink)
        health.record_asr(sink, settings)
