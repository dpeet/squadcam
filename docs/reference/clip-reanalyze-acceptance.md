# Reanalyze and trim a clip — acceptance runbook

Confirms the one natural-language box (web clip view + Slack DM card) reanalyzes a clip around the owner's note, trims its source when asked, and keeps every surface current. Decisions and what shipped: [`docs/complete/clip-reanalyze-2026-09.md`](../complete/clip-reanalyze-2026-09.md) (D1–D16).

**Legend:** ✓ = verified by the builder; ☐ = you (Devon) run it — it needs the live container, Slack, real clips, or the capture PC.

## Automated evidence (already green)

- ✓ From `backend/`: `uv run ruff check .` clean; `uv run ty check src` clean; `uv run ty check tests` clean; `uv run pytest -q` green, including the slow real-ffmpeg trim tests (`tests/test_trim.py`: keyframe snap, 3-stream cut, mode kept, no `.kftrim.part` left, byte-identical source on a failed cut, a source replaced mid-cut left alone, the `trim_originals/` link holding the pre-cut bytes).
- ✓ From `frontend/`: `npm run build` clean.
- ✓ An earlier 19-row phrasing table passed live on the DGX (`qwen38-flash-next-vllm` via `auto-vision`) on 2026-09-26, 19/19, and the Gemini pass reached 18/19 rows across the chain (both models' free-tier daily quota, 20 requests/model, ran out before the last row); no row misparsed. The prompt and the table have changed since. D14 (2026-09-26) moved trim judgment to the model (two answer shapes; code checks only that numbers come from the note and the span fits the clip), after clip 298's "trim off 1 second at the end" was dropped by the old wording templates in the first live Slack test; the current 49-row table (negatives included) passed live on the DGX on 2026-09-26, 49/49, and Step 1 below reruns it after deploy.

## Preconditions

1. ☐ Back up the live DB before the first deploy that carries this work (Phase 2 adds `clip_edit_requests` and two `clips` columns): `sqlite3 $SQUADCAM_DATA_ROOT/app_data/killfeed.db ".backup $SQUADCAM_DATA_ROOT/app_data/killfeed.pre-reanalyze.db"`.
2. ☐ Deploy on the server: `git pull --ff-only && docker compose down --remove-orphans && docker compose build && docker compose up -d`. The container logs show the worker starting with no `edit requests interrupted` warning.
3. You are signed into Slack as a clip owner with a mapped `slack_user_id`; you can open `https://squadcam.example.com`; you can see the capture PC's drop folder and its `.sync/Archive`.

## 1. The phrasing table on the DGX, plus a Gemini smoke (parse only, no request row)

The image has neither pytest nor `tests/`, so run it natively on the server from `backend/`:

- ☐ `SQUADCAM_INTENT_LIVE_DGX_URL=<router :8444 URL> uv run pytest -m slow tests/test_edit_intent.py -k dgx` — **Expect:** 49 passed. A failed negative row (a trim where the table expects none) is a prompt problem: fix `prompts/edit_intent.md`, not the code.
- ☐ `SQUADCAM_INTENT_LIVE_GEMINI_KEY=<free key> uv run pytest -m slow tests/test_edit_intent.py -k gemini` — **Expect:** 3 passed (one trim, one focus note, one ambiguous no-trim). Only 3 rows, run once, because Gemini is only the fallback and the DGX pass above is the real check on the prompt, while the free key's 20 requests/day per model is also the production fallback's budget (the full table used it up on 2026-09-26). Use the free key only: the smoke never reads `SQUADCAM_GEMINI_API_KEY_PAID`, so a 429 fails the row rather than spending money.

Rerun the DGX table whenever the resident vision model changes and the Gemini smoke whenever `SQUADCAM_GEMINI_MODELS` changes, because a parsed trim cuts with no confirm step. Both skip unless their variable is set, so a plain `uv run pytest` never calls either provider.

## 2. Acceptance 1 — reanalyze from the Slack DM

4. ☐ On a recent clip's DM card, click **Reanalyze or trim**. **Expect:** a modal titled "Reanalyze or trim", placeholder mentioning "the ragdoll at 0:37" and "keep 10–18s", and the hint "Trims permanently cut the original on the capture PC."
5. ☐ Type a focus note with a time and no cut verb (e.g. "the ragdoll at 0:37 is the whole point") and Send. **Expect:** the modal closes and the card changes to "Working on your note: “…”", then to each stage name followed by "Your note: “…”", with no buttons.
6. ☐ Wait a minute or two. **Expect:** the card updates in place: a new title/caption about what the note named, "Rewritten from your note" instead of the confidence line, "Updated from your note", and the Post / Delete / Reanalyze or trim buttons back. The clip was **not** trimmed (its length on the web is unchanged).
7. ☐ Open the clip on the web. **Expect:** the poster thumbnail is from around the moment the note named.

## 3. Acceptance 2 — trim

8. ☐ On a ~45s clip, send "trim this to 10–18 seconds" (web box or Slack). **Expect while it runs:** web shows "Trimming to 0:10.0–0:18.0… this takes a minute or two."; the DM card shows "Trimming to 0:10.0–0:18.0…", then "Cutting to 0:10.0–0:18.0…" during the cut and "Trimming to 0:10.0–0:18.0 · <stage>" otherwise, with no buttons.
9. ☐ **Expect in the DM when it lands:** the original DM video is still there; below it, a **new** video message (the ~8s cut) and a **fresh card** under it; the old card now reads "Trimmed, new version below." with no buttons. The fresh card ends up showing "Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s). Your note: “…”" and fresh AI copy.
10. ☐ **Expect on the web:** the player plays the ~8s cut (no stale cached video: the URL carries `?v=`), the duration reads ~8s, and the box shows "Updated. Trimmed to 0:10.0–0:18.0 (8.0s of 45.0s)".
11. ☐ On the **capture PC**, check the source file. **Expect:** it is now ~8s, and it **stays** shortened after a few minutes (a receive-only Resilio folder set to overwrite changed files would silently revert it; the folder mode couldn't be read from the server). Note whether `.sync/Archive` holds the pre-trim file.
12. ☐ On the server: `ls -la $SQUADCAM_DATA_ROOT/app_data/media/trim_originals/`. **Expect:** `{clip_id}-{request_id}.mp4` at the pre-trim size.
13. ☐ Exactly one analysis ran: `sqlite3 …/killfeed.db "select json_extract(detection_json,'\$.trigger'), json_extract(detection_json,'\$.request_id'), json_extract(detection_json,'\$.trim_offset_s') from clips where id=<id>"`. **Expect:** `reanalyze|<request id>|10.0`.

## 4. Acceptance 3–5

14. ☐ **Acceptance 3.** Edit a clip's title on the web. **Expect:** the DM card shows the new title within a few seconds, and a Post then carries it into the channel.
15. ☐ **Acceptance 4.** After a reanalysis: `select json_extract(detection_history,'$[#-1].title'), json_array_length(detection_history) from clips where id=<id>`. **Expect:** the previous title, and one entry per reanalysis.
16. ☐ **Acceptance 5.** Post a clip, then reanalyze or trim it. **Expect:** the channel message is untouched; the card's button reads "Post again to …"; posting again makes a new channel message. For a co-op angle, only that angle reposts, as "{player}'s angle · {group title}".

## 5. Retry and failure paths

17. ☐ **Ambiguous trim.** Send "trim out the boring part". **Expect:** no cut; the note is still used for the reanalysis. Then send "trim to 10–18, the ragdoll at 0:37 is why I saved it" on a ~45s clip. **Expect:** no cut (the span would cut the moment the note names). Since D14 the model declines both, and each shows a red "Not trimmed: <the model's reason>" line (a :warning: line on the DM card) in place of "Updated.", e.g. "Not trimmed: keeping 10–18s would cut the ragdoll at 0:37 you said matters". A focus note with no cut request ("the ragdoll at 0:37 is the whole point") shows no such line. The same red line names the code's reason when the model asked for a cut the code refused (a number not in the note, a span past the clip's end by more than 1.5s, one that leaves nothing or is under 1s, or one that keeps the whole clip), e.g. "cut the last 30 seconds" on a 20s clip reads "Not trimmed: that cut would leave nothing of the 20.0s clip". An end within 1.5s past the clip's end is the clip's end: "trim to :14 - :20" on a 19.99s clip keeps 0:14.0–0:20.0.
18. ☐ **Retry.** If any request fails, its card shows the error and **Try again** (web: Retry; the web box enables Retry while the note is unchanged and Send only once you edit it). **Expect:** the retry never re-cuts or re-posts a video: after a "Trimmed, but the analysis failed" retry, no new DM video or card appears; only the analysis reruns.
19. ☐ **Cloud fallback (Gemini, then OpenAI)** (only if the DGX happens to be down or has no vision model resident): a first request fails "The analyzer is busy. Try again in a few minutes."; its Retry parses and analyzes via Gemini (stage `analyzing_gemini`, "Analyzing with Gemini…"; `select json_extract(intent,'$.provider') from clip_edit_requests where id=<rid>` → `gemini`), and if Gemini fails or isn't configured it falls through to OpenAI (stage `analyzing_openai`, "Analyzing with OpenAI…"; `detection_json.provider` → `openai`, and `intent.provider` → `openai` when `SQUADCAM_OPENAI_INTENT_ENABLED` is on).
20. ☐ Delete stays refused while a request is queued or running ("clip is being edited"), and Post is withheld after a trim whose rebuild or analysis failed until its Retry succeeds. In that failed-trim state Delete works on both the web and the DM card (it also removes the `trim_originals/` link).

## 6. Undo trim

21. ☐ Right after a trim lands (step 10), **Expect:** the web box shows **Undo trim** beside Send, and the fresh DM card carries an **Undo trim** button after "Reanalyze or trim". A plain reanalysis after the trim removes both (an Undo would overwrite that newer copy).
22. ☐ Click **Undo trim** on the web. **Expect while it runs:** the button row turns into "Restoring the original…" → "Rebuilding the video…" → "Updating Slack…" → the analysis stages; Post and Delete are disabled; the DM card shows "Undoing the trim…" / the stage with no buttons.
23. ☐ **Expect when it lands:** the web box reads "Updated." and "Trim undone. Back to 45.0s" (the pre-trim length); the player plays the full clip; the DM has a new video message with a fresh card, and the previous card reads "Trim undone, original below." with no buttons; the copy was re-analyzed with the trim's own analysis note, if it had one.
24. ☐ On the server: `ls -li "<drop>/<name>.mp4" $SQUADCAM_DATA_ROOT/app_data/media/trim_originals/`. **Expect:** the source is the pre-trim size and `<clip>-<request>.mp4` is gone (the Undo consumed it: the source now is that inode). On the capture PC, the file is full length again and stays so.
25. ☐ From Slack, as a user who does not own the clip, click **Undo trim** on a trimmed clip's card (or ask the owner to check with a second account). **Expect:** "Only the clip's owner can do this." and nothing queued. Two trims in a row, then two Undos: the first restores the state after the first trim, the second the original.

## Manual restore of a pre-trim original

Use **Undo trim** while it is offered. When it isn't (a later note ran since the trim) but the link still exists, restore from it by hand (the clip id and request id are in the file name):

1. ☐ `cp --preserve=mode,ownership $SQUADCAM_DATA_ROOT/app_data/media/trim_originals/<clip>-<request>.mp4 "<drop>/<name>.mp4.kftrim.part"` — the `.part` suffix keeps Resilio and ingest off the half-written copy. Check the owner is uid 1000 (`chown 1000:1000` if not).
2. ☐ `mv "<drop>/<name>.mp4.kftrim.part" "<drop>/<name>.mp4"` — an atomic replace; Resilio syncs the full-length file back to the capture PC.
3. ☐ Re-make the rendition and put the row back, with the server stopped (live-DB writes only with the server stopped, after a `.backup`, per AGENTS.md): `docker compose stop squadcam`, take the `.backup`, then run the snippet below with `docker compose run --rm squadcam uv run --frozen --no-dev python -c '<snippet>'`, then `docker compose up -d`. The snippet checks `edit_json` before resetting `web_rendition_path`, because a clip served from an auto-edit copy (`edit_json.copy_path`) would otherwise keep pointing at a copy cut from the old source. It nulls `hud_events_json` and re-reads it from the rebuilt rendition, as `trim._rebuild` and the edit worker do on Undo trim, because the stored HUD events sit on the shortened source's clock (`read_clip_hud` is inert unless `SQUADCAM_HUD_ENABLED`, and takes 2–3 min of OCR on a 45 s clip). `capture_time_before` is the request's `json_extract(intent,'$.trim.capture_time_before')` (the trim moved a FILENAME clip's END instant earlier; the restore moves it back).

   ```python
   from datetime import datetime
   from pathlib import Path
   from sqlmodel import Session
   from squadcam_backend import process
   from squadcam_backend.db import engine
   from squadcam_backend.hud.timeline import read_clip_hud
   from squadcam_backend.models import Clip
   r = process.process_clip(Path("<drop>/<name>.mp4"), CLIP_ID)
   with Session(engine) as s:
       c = s.get(Clip, CLIP_ID)
       edit = c.edit_json or {}
       if edit.get("copy_path"):  # a live auto-edit copy: the rebuilt rendition supersedes it
           Path(edit["copy_path"]).unlink(missing_ok=True)
           c.edit_json = {**edit, "mode": None, "copy_path": None, "copy_duration_s": None,
                          "cleared_at": datetime.now().isoformat()}
       c.web_rendition_path, c.thumbnail_path = str(r.rendition_path), str(r.thumbnail_path)
       c.duration_s, c.audio_mix_json = r.duration_s, r.audio_mix
       c.capture_time_utc = datetime.fromisoformat("<capture_time_before>")
       c.hud_events_json = None  # events on the shortened source's clock
       s.add(c); s.commit()
   read_clip_hud(CLIP_ID, only_if_missing=True)
   ```
4. ☐ Send an empty note from the web box (the plain re-run) to rewrite the copy for the full clip.

## If something's off

- The card never leaves "Working on…": check `docker logs squadcam | grep "edit request"`; a request RUNNING across a restart is requeued once and failed on the second crash.
- "Couldn't trim the clip (…). The original is untouched.": the detail names why (source missing, outside the drop, changed mid-cut); nothing was written to the drop.
- A trimmed file reappears full length on the PC: the Resilio folder is overwriting changed files; stop trimming and restore from `trim_originals/`.
