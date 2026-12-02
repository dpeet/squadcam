# the server runbook prompt — detection cand3 bench (second half)

Paste the block below into a Claude Code session on the server started in `<repo>`. Target: Opus 5.5 at its default effort. The Mac half (harness, candidate prompts, 34-clip fixture) landed on main on 2026-11-02; this prompt runs the bench and writes up the result.

```text
You're running the second half of a detection prompt bench for Squadcam, the clan clip pipeline in this repo. Read AGENTS.MD first (Live system section) and docs/todo/detection-tuning.md (items 4.3 and 4.4, and the Settled bullets) before acting.

# Goal
Measure whether the candidate judgment prompts (cand3) catch more owner-labeled highlights than the production prompts on the live DGX vision lane, without an unacceptable jump in false positives, and record the result where the next session will find it.

# Context
- Harness: scripts/bench_detection_tuning.py (prepare → run) and scripts/judge_verdicts.py (judge → gating). Its README section "Prod vs candidate prompt bench (2026-11-01)" in bench-results/detection-tuning-2026-09-29/README.md has the exact commands and the 34-clip CLIPS list. Fixture: bench-results/detection-tuning-2026-09-29/fixtures.json (34 clips, 7 with expected_post false).
- Configs: live.router.prod.prod (production prompts) and live.router.cand3.prod (backend/src/squadcam_backend/prompts/candidates/*.cand3.md). Both hit the DGX piggyback router (auto-vision), which serves whatever vision model is resident and never swaps, because the DGX is shared by the family.
- Policy (Devon, 2026-11-02): the verdict goes to the owner's DM and the owner decides, so a missed highlight costs more than a flagged dud. Recall is the primary metric; false positives are watched, not a veto. Owners' bars differ.
- This checkout is the production compose directory. The container runs from an image, so pulling source changes nothing live until someone runs dcub.

# Steps
1. `git pull --ff-only` on main. Confirm HEAD contains the cand3 prompt files and the 34-clip fixture.
2. Snapshot the DB: `sqlite3 $SQUADCAM_DATA_ROOT/app_data/killfeed.db ".backup dev/killfeed.bench.db"` (never cp, because WAL mode makes cp miss recent rows). The bench reads only this copy.
3. Check the environment before spending DGX time: from backend/, `SQUADCAM_DB_PATH=<repo>/dev/killfeed.bench.db` plus a native `SQUADCAM_MEDIA_ROOT=$SQUADCAM_DATA_ROOT/app_data/media` (the repo-root .env may carry container paths, so confirm what Settings resolves). Confirm `detect.edit_adapter_on` is true for Battlefield 6 here, because production has SQUADCAM_AUTO_EDIT_ENABLED=true and the bench must match it. Confirm the router answers a /v1/models call and note which vision model is resident. Confirm TYPESAFE_API_KEY is available to judge_verdicts.py (env or ~/.claude/runtime-secrets.json).
4. Run `prepare` for all 34 clips, then both `run` configs with `--reps 3`, inside one detached tmux session (e.g. `kf-cand3-bench`, logging to dev/cand3-bench.log), because ~204 sequential requests outlive a Claude session. Runs resume from matching rows, so a relaunch after an interruption is safe. Judge completion by the result .jsonl files having 34 × 3 rows per config, not by a done echo.
5. When both configs are complete: `judge --configs live.router.prod.prod,live.router.cand3.prod`, then `gating` with the same configs.
6. Write up (see Output), commit on main with a conventional message, and push. Bench-only files: results, README, todo.

# Success criteria for the write-up
- Per clip and per repeat: owner label, prod call + confidence, cand3 call + confidence, from judge/gating.md.
- Totals per config: recall (TP / labeled highlights), false positives (any confidence) out of 7 negatives, clips whose call flips across repeats, and wrong facts from the judge on the 16 clips that have facts.
- The non-kill highlights called out by name (292, 270, 188, 274, 136, 320, 153, 279, 261, 265) and the single-skill-kill highlights (169, 171, 175, 220, 313): did cand3 move them, and in how many of 3 repeats?
- Provenance: model_answered for every row (flag any run where the resident model changed mid-bench, because that invalidates the comparison), median latency per config.
- A one-paragraph recommendation: adopt cand3 into production, revise it, or drop it, with the evidence. Adopting is Devon's call; do not edit the production prompts.

# Output
- A new section in bench-results/detection-tuning-2026-09-29/README.md ("cand3 vs prod, <date>") with the tables and the recommendation, leading with the answer.
- docs/todo/detection-tuning.md: update the 4.3 sub-bullet with the result and the next step, and add a calibration-log row.
- Your final message: the recommendation first, then recall and false-positive totals for both configs, then anything you could not run.

# Constraints
- Live DB and media are read-only to you. No container restart, no dcub, no writes under any synced hostname folder.
- Use only the router lane. Never post a model id to the model server directly, because a non-resident id swaps the DGX and evicts the family's model.
- Fix only harness bugs that block the run, in scripts/, and say what you changed. Leave prompts and app code as they are.

# Stop rules
- Router 503 (no vision model resident) or the DGX busy: wait and retry with backoff for up to an hour, then stop and report what completed.
- More than 3 consecutive failed requests of any other kind: stop the tmux run and report the errors.
- A harness refusal about stale rows or a payload version: rerun with a fresh `--tag` rather than deleting rows.
- Missing TYPESAFE_API_KEY: finish the runs anyway. `gating` reads the judge files, so without the key compute the post-call tables (recall, false positives, flips) straight from the run .jsonl rows' final verdicts against fixtures.json, and report that fact grading and gating.md are pending.
```
