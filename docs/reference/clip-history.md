# Reconstructing a clip's history

Everything a person or the pipeline did to a clip is recoverable from the live DB while the clip exists, read-only and safe with the server running. Container logs go to journald (`logging.driver: journald`) and survive `dcub` (`journalctl` reads across recreates — logs from before the rename are under `CONTAINER_NAME=killfeed` and later ones under `CONTAINER_NAME=squadcam`; `docker logs` shows only the current container), adding timing and the Slack user. A deleted clip leaves no rows (`clip_delete.delete_clip_core` removes the clip, its exports and its edit requests), so its only trace is the `deleted clip N` log line.

Where each part lives:

- **What the process stage or co-op sync ran with:** `clips.process_json` (`encoder`, `selected`, `tonemapped`, `color_transfer`, `hw_rejected`, `fallbacks`) for the rendition encode, `edit_json.copy_process` for a live auto-edited copy, and `clips.sync_json` (`outcome`, `anchor_clip_id`, `sharpness`, `min_xcorr`, `max_lag_s`, `failed_tracks`, `detail`) for the last co-op audio sync attempt.
- **What the pipeline cut or proposed:** `clips.edit_json` (auto edit outcome, the story-cut proposal and who clicked Trim / Keep whole / Undo; field list in AGENTS.md's auto editor entry). The model's raw story cut is `detection_json.edit_proposal`; when `edit_json` has no `proposal` key, the owner was never offered one (e.g. the story cut was the whole clip).
- **What people asked for:** `clip_edit_requests`, one row per reanalyze, trim, undo trim, story-cut apply or undo, with the note, `source` (`web`/`slack`), `requested_by_user_id`, the parsed `intent` and the `result`. `kind` NULL is a note (a reanalyze, plus a trim when `intent` carries `start_s`/`end_s`); otherwise `undo_trim`, `auto_edit` or `undo_auto_edit`.
- **Earlier verdicts:** `clips.detection_history`, one entry per replaced verdict (`title`, `caption`, `detection_json`, `replaced_at`, the `request_id` that replaced it); the current verdict is `clips.title`/`caption`/`detection_json`.
- **Slack:** `exports`, a `target='slack'` row per DM (`DM_SENT`), which a game-channel Post turns into `POSTED` (a Post with no DM adds the row), and one `target='slack:bros'` row per send to the shared channel (`SQUADCAM_SLACK_BROS_LABEL`) (`POSTED`/`FAILED`). The DB doesn't record who clicked the shared-channel send button; only a send from the web logs the name (`app.export_clip_bros`).
- **Not in the DB:** views and opens. The logs have public-embed page views and video starts (`public embed:`) and Slack side-panel opens (`entity_details_requested:`).

## Queries

Set `DB=$SQUADCAM_DATA_ROOT/app_data/killfeed.db` on the server. Find the clip from its Slack title:

```bash
sqlite3 -readonly "$DB" "select id, title, created_at from clips where title like '%Zipline%'"
```

Then set `:id` and run the timeline:

```bash
sqlite3 -readonly -header -column "$DB" <<'SQL'
.param set :id 322
select c.id, u.real_name owner, c.created_at, c.published_at, c.edited_at, round(c.duration_s, 1) dur,
       coalesce(json_extract(c.edit_json,'$.mode'), json_extract(c.edit_json,'$.skipped')) auto_edit,
       json_extract(c.edit_json,'$.head_cut_s') head_cut, json_extract(c.edit_json,'$.reasons') reasons,
       json_extract(c.edit_json,'$.proposal.decision') proposal
from clips c join users u on u.id = c.owner_user_id where c.id = :id;
select json_extract(detection_json,'$.edit_proposal.keep_start') model_keep_start,
       json_extract(detection_json,'$.edit_proposal.keep_end') model_keep_end,
       json_extract(detection_json,'$.edit_proposal.story') story
from clips where id = :id;
select r.id, r.created_at, coalesce(r.kind, 'note') kind, r.source, u.real_name who, r.status, r.note,
       json_extract(r.result,'$.duration_before') dur_before, json_extract(r.result,'$.duration_after') dur_after,
       json_extract(r.result,'$.provider') provider
from clip_edit_requests r left join users u on u.id = r.requested_by_user_id
where r.clip_id = :id order by r.id;
select h.key n, json_extract(h.value,'$.replaced_at') replaced_at, json_extract(h.value,'$.request_id') by_request,
       json_extract(h.value,'$.title') title, json_extract(h.value,'$.caption') caption
from clips c, json_each(c.detection_history) h where c.id = :id
union all
select 'now', edited_at, null, title, caption from clips where id = :id;
select id, target, status, created_at, posted_at from exports where clip_id = :id order by id;
SQL
```

The last two results answer "how did it compare to before the reanalyze": each history row is the verdict a request replaced, and `now` is the current one. A reanalyze never changes the length; only a trim (`dur_before`/`dur_after`) or the auto edit's copy (`head_cut`) does.

Which encoder made recent clips, any process-stage fallbacks, hardware probe rejections, and co-op audio sync outcomes. The probe-rejection query deliberately ignores `h264_nvenc`, because NVENC is compiled into jellyfin-ffmpeg but the server has no NVIDIA GPU, so every the server clip records that rejection:

```bash
sqlite3 -readonly -header -column "$DB" <<'SQL'
select id, json_extract(process_json,'$.encoder'), json_extract(process_json,'$.selected'), json_array_length(process_json,'$.fallbacks') from clips order by id desc limit 20;
select id, json_extract(process_json,'$.hw_rejected') hw_rejected, json_extract(process_json,'$.fallbacks') fallbacks from clips where json_array_length(process_json,'$.fallbacks') > 0 or json_extract(process_json,'$.hw_rejected.h264_qsv') is not null or json_extract(process_json,'$.encoder') != json_extract(process_json,'$.selected') order by id desc limit 20;
select id, coop_group_id, sync_offset_source, round(sync_offset_s, 2) offset_s, json_extract(sync_json,'$.outcome') outcome, round(json_extract(sync_json,'$.sharpness'), 2) sharpness, json_extract(sync_json,'$.failed_tracks') failed_tracks, json_extract(sync_json,'$.detail') detail from clips where sync_json is not null order by id desc limit 20;
SQL
```

The log side (Slack user ids map to `users.slack_user_id`; container logs go to journald and survive `dcub`, while `docker logs` shows only the current container):

```bash
journalctl CONTAINER_NAME=squadcam CONTAINER_NAME=killfeed --since '2026-10-20' --no-pager | grep -E 'clip 322\b' | grep -v 'GET /'
```
