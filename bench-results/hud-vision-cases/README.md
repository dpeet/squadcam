# HUD vision hard-case set (Battlefield 6)

A reference set of 28 hard Battlefield 6 frames for comparing vision models on reading the HUD: every on-screen element with its exact text, kind, box and meaning. The frames are the 28 of the 2026-10-14 blinded HUD inventory trial ([`../hud-inventory-2026-10-14/sonnet-vs-ocr-trial.md`](../hud-inventory-2026-10-14/sonnet-vs-ocr-trial.md)): jet and pod HUDs, downed and deploy screens, squad wipes, chat, kill feeds with blurred names. More frames from the full-history run are meant to join later in the same shape.

## Layout

- `cases.json`: `{version, set, cases: [...]}`; each case has `id` (`bf6_<clip>_t<seconds>`), `clip_id`, `t`, `category`, `description` (why the frame is hard), `images[]` (`path`, `sha256`, size, source), `reference` (path) and `certainty` (`certain` only when every element is `agreed`).
- `images/`: each frame as a 1280×720 JPEG (quality 90, 4:4:4), re-encoded from the trial's PNG renditions; 4.9 MB in total.
- `reference/<case_id>.json`: one reference answer per case: `screen_state` and `vehicle` (null where the two Sonnet runs disagreed), `screen_meta_candidates`, `elements[]`, and `not_on_screen[]` (claims a method made that are not on screen, so a scorer can count them as hallucinations).
- `apply_verdicts.py`: writes the eye-review verdicts back into `reference/` (see Verification).
- `extract_source_frames.py`: decodes each case's frame from the clip's source capture (`clips.original_path`, read-only) at native size, tone-mapped with `process.py`'s `_TONEMAP` where HDR, picking the source frame (t + k/fps, k from −2 to +1) closest to the 720p image by mean pixel difference; `source-frames.json` records size, codec, HDR, the difference per k, the chosen k and the review page's asset URL. The AV1 HDR sources match one frame early (k = −1) except 308 and 310. The frames themselves live only in the page's asset store.
- `build_review_page.py`, `review_page.html`, `review-items.json`: build the review page (template plus items) with its priority tiers from an export of the `verdicts` collection.

## Reference elements

Each element is one row of the trial judge's per-frame reference, matched to what the three trial methods (Sonnet unaided, current OCR + DGX vision, Sonnet given the OCR hint) said about it.

- `text`: the text exactly as shown, or null for icons and imagery. Conventions: a kill-feed row is `killer [weapon] victim`; ` / ` separates rows of a list; `;` separates the parts of a grouped element (a ticket count and its flags); `?` or `...` marks characters nobody could read.
- `kind`: objective, kill_feed, banner, ribbon, squad, chat, vehicle_hud, minimap_compass, ammo_gadget, screen, world_marker_other.
- `box`: `[x0, y0, x1, y1]` on a 0–1000 grid of the frame, origin top left (pixel = grid × 1.28 across, × 0.72 down). `box_source` says where it came from: `ocr` (snapped to RapidOCR's pixel boxes for the element's text), `manual` (placed by eye on the frame because the model boxes missed), or the method whose box was used. Boxes were checked by eye on every frame for gross misses only; tight edges are not guaranteed.
- `meaning`, `judge_label` (the judge's description of the element), `judge` (the judge's verdict per method: C correct, W wrong, M missed, U unresolved, plus its note) and `candidates` (each method's text, meaning and box for this element; the OCR + DGX entry also lists the raw OCR strings inside the box).
- `status`: `agreed` (at least two methods judged correct), `judge_only` (fewer than two; the reading rests on the judge's own look at the frame) or `unresolved` (the frame could not settle it, or the judge could not read it); after Devon's review, `verified`, `partial` (cut off, e.g. a chat line mid-scroll; `text` null) or `unreadable` (on screen but illegible; `text` null), with the seed's status kept as `seed_status`. `flags`: `judge_moderate_confidence` and `meaning_unsettled` (every method read the same text and nobody knew what it means).
- `verified_by`: null until Devon checks the element; then `"devon"`, with `verified_text`, `review_choice`, `box_wrong`, `review_note`, `verified_at`, the pre-review text and meaning kept as `seed_text`/`seed_meaning`, `devon_note` (his typed explanation when he answered "None is right") and `verified_candidate` (his whole pick when the element's text is only its own row of it).

Counts at seeding: 417 elements (345 agreed, 44 judge_only, 28 unresolved), 2 `not_on_screen` claims, 5 cases with a screen-state disagreement.

## Verification

Devon checks answers by eye on a private claude.ai page, https://claude.ai/artifact/FEpAN42gHR1iERFAA35i3V . It holds 115 items: the 33 unresolved items (28 elements and 5 screen-state disagreements), the 44 judge-only elements and 38 agreement spot-checks (the 10 meaning-unsettled agreements plus one random agreed element per case, seed 20261014), so agreement itself gets checked. The queue is ordered by the value of an answer, in tiers he can stop after (`build_review_page.py` holds the rules): A re-checks answers that disagree with OCR on the source capture, B the kinds the HUD reader and detection use (kill feed, banners, squad, objective, screen state) with meaning disagreements first, C the remaining unresolved and judge-only items, D the spot-checks; items already answered sit in a collapsed "Answered earlier" list. Each card shows the element cut from the source capture at its own pixel size with its box, a 720p toggle for the rendition frame the methods saw, a tap-to-open full-resolution viewer with pinch and scroll zoom, and the candidate readings side by side; one tap picks a reading, or "None is right" takes a typed correction, or Skip. "Box is off" flags a bad box. A re-check answer is saved with `recheck: "source"` and the earlier answer under `previous`.

Each answer is a document in the page's `verdicts` collection, id `<case_id>:<element_id>`, body `{case_id, element_id, choice, sources, text, meaning, box_wrong, note, decided_at}`. To write them into `reference/`:

1. ArtifactData `action: "list"`, `url` as above, `collection: "verdicts"`, `query.limit: 1000`, `out_dir: <dir>` (one JSON file per document).
2. `python3 apply_verdicts.py <dir> --overrides <json> --dry-run`, then without `--dry-run`. It also takes a JSON list or JSONL of the list result. A re-run is safe; the latest verdict per item wins, and Skip changes nothing. A "None is right" answer is usually typed as an explanation, so it is applied only through an overrides entry that writes the reference the way the explanation says (see the script's docstring; pass 1's is `verdict-overrides-pass-1.json`, results in `devon-pass-1.md`).

The agreed elements outside the spot-check sample stay `verified_by: null`; the spot-check error rate is the evidence for how far to trust them.

## Running a model against it with llm-bench

The set follows `../llm-bench/vision_test` where it fits: a versioned `cases.json` with `id`, `category`, `description`, `images[].path` + `sha256` and `certainty`, images beside it, ground truth kept out of the image paths. It does not drop in unchanged, because that harness is built around the visitor-analysis task:

- `manifest.py`'s `BenchmarkCase` forbids extra fields and requires visitor fields (`expected_title`, `expected_person_present`, `trigger_camera`, camera names `garage_amcrest`/`porch_amcrest`), so `run_suite validate` rejects this manifest. Ground truth here lives in `reference/` files, not inline claims.
- `VisionProvider.run_benchmark` validates every answer against `VisitorAnalysisResponse`, so HUD answers would score as schema errors. Call the provider layer below it (`VisionProvider._dispatch(model_info=MODEL_REGISTRY[key], prompt=..., images=prepare_images([path]), system_prompt=..., response_schema=..., use_claude_cli=False)`, which returns the raw text) or give `run_benchmark` a response-model parameter.
- `scoring.py` and the judge rubrics score titles, person presence and claims. A HUD scorer needs to match predicted elements to reference elements (box overlap plus text), then count exact text, meaning errors, misses and `not_on_screen` hits, as the trial judge did.
- The prompt and answer schema to use are the trial's element-listing task: `VLM_PROMPT` in `../hud-inventory-2026-10-14/inventory.py` (with or without the OCR hint), answering `{screen_state, vehicle, mode_hint, elements: [{name, kind, box, text, meaning}]}`.
- Images are 1280×720 (the harness fixtures are 704×480); `pipeline.prepare_images` re-encodes them unchanged in size.
