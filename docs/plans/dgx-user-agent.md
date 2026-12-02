# Plan: a distinct User-Agent on every Squadcam → DGX request

**Status (2026-10-23):** implemented as planned, uncommitted. `ruff`, `ty` and `pytest -q` pass (1626 passed, 56 skipped). Still to do: deploy (`dcub`), then the DGX session confirms `ua="squadcam/…"` in the router log.

## Summary

Every HTTP call Squadcam makes to the DGX gets the header `User-Agent: squadcam/<version> (<component>)`. One shared helper builds the request object, and callers keep calling `urllib.request.urlopen` themselves, so the bench scripts that monkeypatch `urlopen` keep working. This is small work: no todo, a single slice. Evolution 8.

## 1. Requirements

- **Why:** the DGX attribution session asked for it. Today the router logs Squadcam as `client="ts:dpeet@github" ip=100.116.186.71 ua="Python-urllib/3.14"`, which is indistinguishable from the owner's own scripts on the server.
- **Format:** `squadcam/<version> (<component>)`. `<version>` is `importlib.metadata.version("squadcam_backend")`, today `0.1.0`, which never changes. That's fine, because the component carries the attribution and the version only needs to be stable.
- **Components:** `detect`, `rescore`, `reanalyze`, `edit-intent`, `coop`, `hud-icon`, `models-probe`, `asr`, `rg-bringup` and `bench`.
- **Out of scope:**
  - Calls that don't go to the DGX: `covers.py` (SteamGridDB, already sends its own UA) and `scripts/judge_verdicts.py` (JEV).
  - Gemini, which goes through the google-genai SDK.
  - The rg-api grab path, which already carries `caller`.
- **Done when:**
  - The router log shows `ua="squadcam/…"` for Squadcam traffic, and `grep -rn "urlopen" backend/src scripts` leaves no DGX call that builds its request without the helper.
  - `uv run ruff check`, `uv run ty check` and `uv run pytest -q` pass (all from `backend/`).
  - Each caller has a test asserting the header.

## 2. Inventory: every Squadcam → DGX call site

| Call | File / function | Component |
|---|---|---|
| `GET /v1/models` reachability probe | `detect._probe_dgx` (also reached through `vision_resident`) | `models-probe` |
| `POST /v1/chat/completions` | `detect.call_vlm`, whose callers are listed in the next four rows | from the caller |
| ↳ detection verdict, plus its adapter-less retry | `detect.detect_clip`, `detect._retry_without_adapter` (whose only caller is `detect_clip`) | `detect` |
| ↳ second-pass rescore | `detect.maybe_rescore` | `rescore` |
| ↳ reanalysis | `detect.reanalyze_clip` | `reanalyze` |
| ↳ trim intent parse | `edit_intent.py` | `edit-intent` |
| ↳ co-op synthesis | `coop.py` | `coop` |
| ↳ weapon-icon class | `hud/timeline.py` | `hud-icon` |
| `POST /transcribe_upload` (:8443) | `asr._post_multipart` | `asr` |
| `POST /v1/rg/bringup` | `rg_bringup._call` | `rg-bringup` |
| Bench GETs and POSTs | `scripts/bench_rg_vs_dgx.py` (`_get_json`, and the streaming chat POST in the function that builds `urllib.request.Request` with `Authorization: Bearer none`), `scripts/bench_detection_tuning.py` (`_get_json`) | `bench` |

`bench_detection_tuning.py` and `bench_d44_router_lane.py` send their chat requests through `bench_rg_vs_dgx`'s POST, not through `call_vlm`: they import that module and wrap its `urlopen`. Tagging that one POST therefore tags all three scripts. `vision_resident` (used by `backfill_detection`) reaches the DGX only through `_probe_dgx`, so the `models-probe` tag covers it.

## 3. Design

**Option 1 (recommended):** add a `dgx_request(url, component, *, data=None, headers=None, method=None) -> urllib.request.Request` helper in a new `backend/src/squadcam_backend/dgx_http.py`. It merges `User-Agent` into the given headers and returns the `Request`.

- **Component type:** `component` is typed as a `Component = Literal["detect", "rescore", "reanalyze", "edit-intent", "coop", "hud-icon", "models-probe", "asr", "rg-bringup", "bench"]`, because `ty` then catches a typo like `edit_intent` that a bare `str` would send to the router.
- **Version:** read once at import from `importlib.metadata.version("squadcam_backend")`. If that raises `PackageNotFoundError`, it falls back to `"unknown"`, so the module never fails to import when the package isn't installed.
- **Callers keep their own `urlopen`:** the call sites, their error handling and the existing tests stay as they are.
- **`call_vlm`** gains a `component: Component = "detect"` keyword argument. Its non-detection callers pass their own:
  - `maybe_rescore` passes `rescore`, and `reanalyze_clip` passes `reanalyze`.
  - `edit_intent` passes `edit-intent`, `coop` passes `coop`, and `hud/timeline` passes `hud-icon`.
- **`_probe_dgx` keeps its two-argument signature** `(base, timeout)` and always tags its request `models-probe`. Many tests in `test_detect.py` and `test_backfill_detection.py` replace it with `lambda base, timeout: …` fakes, and a new keyword argument would make each one raise `TypeError`. `vision_resident` is untouched.
- **Bench scripts** (`bench_rg_vs_dgx.py`'s `_get_json` and `stream_request`, and `bench_detection_tuning.py`'s `_get_json`) import the helper and pass `"bench"`. `bench_d44_router_lane.py` makes no request of its own (it calls `bench._get_json` and `bench.stream_request`), so it needs no change. The `:8445` RG terminal host and the `/running` URL are on the same DGX host, so tagging them too is intended.

**Option 2:** a module-wide opener installed with `urllib.request.install_opener(build_opener())` and `addheaders`.

- It's one line, but it's a global side effect.
- It would also tag covers' and Gemini-unrelated urllib calls.
- It can't carry a component.
- Rejected.

**Option 3:** wrap `urlopen` itself in the helper.

- It would break the bench scripts' `urlopen` monkeypatch.
- It would also churn every test that fakes `urlopen`.
- Rejected.

## 4. Lens notes

- **Pre-mortem:**
  - A new DGX call is added later without the helper, and Python-urllib comes back. Mitigation: a short line in AGENTS.md under the DGX bullet saying "DGX requests go through `dgx_http.dgx_request`".
  - A UA that tailscale serve or the router rewrites. Mitigation: a spike was run, see below.
- **Silent failure:** none is added. A header can't fail, and the existing degrade paths are unchanged.
- **Edge cases:** callers that pass their own headers (`Content-Type`, the bench's `Authorization: Bearer none`) are merged, with the caller's keys winning except `User-Agent`. No caller passes a `User-Agent` of its own, and `urllib.request.Request` normalizes header names with `str.capitalize()` anyway, so case variants can't produce a duplicate header. A plain-string `urlopen(url)` GET in the bench scripts becomes `urlopen(dgx_request(url, "bench"))`.
- **Assumptions checked:**
  - `importlib.metadata.version("squadcam_backend")` returns `0.1.0` both locally (`uv run --frozen`) and in the live container (`docker exec squadcam uv run --frozen --no-dev python …`, checked 2026-10-23).
  - The bench scripts run from `backend/` with the app package importable (`bench_detection_tuning.py` already imports `squadcam_backend`), so they can import the helper.
  - No existing test compares a captured request's full header dict. `test_rg_bringup`'s fake response sets `headers = {}`, but that is the response, not the request. Adding a header therefore breaks no existing fake.
  - The router keeps a custom UA unchanged. A one-token `POST :8444/v1/chat/completions` (`auto-text`, served on the RG lane) sent on 2026-10-23 logged `lane=rg client="ts:dpeet@github" ip="100.116.186.71" ua="squadcam/0.1.0 (plan-spike)"`. The router logs `ua=` only on routed chat completions, never on `GET /v1/models`, so the `models-probe` tag is useful only where uvicorn or the model server log the UA.

## 5. Files

- **Create** `backend/src/squadcam_backend/dgx_http.py`. Template: the request construction in `rg_bringup._call`.
- **Modify** these files:
  - `detect.py`: `_probe_dgx` (fixed `models-probe` tag), `call_vlm` (new `component` keyword argument), and the `call_vlm` calls in `maybe_rescore` and `reanalyze_clip`.
  - `edit_intent.py`, `coop.py`, `hud/timeline.py`, `asr.py` and `rg_bringup.py`.
  - `scripts/bench_rg_vs_dgx.py` and `scripts/bench_detection_tuning.py`.
  - AGENTS.md, with one sentence on the DGX bullet.
- **Tests:**
  - A new `tests/test_dgx_http.py` covers the UA format, header merging and the `PackageNotFoundError` fallback.
  - `test_detect.py` asserts the UA on both the `/v1/models` probe and the chat POST, through the existing `urlopen` fakes, and checks that `maybe_rescore` and `reanalyze_clip` pass their component.
  - `test_asr.py` and `test_rg_bringup.py` assert the UA on the captured `Request`.
  - One assertion each covers the components passed by `edit_intent`, `coop` and `hud/timeline`. Each sits in that module's existing test file, which monkeypatches `call_vlm` and checks the `component` keyword.
- **Order:** helper and its test → `detect` probe and `call_vlm` → the other callers → bench scripts → caller tests → AGENTS.md → lint (`uv run ruff check`), type check (`uv run ty check`) and `uv run pytest -q` → deploy (`dcub`) → the DGX session confirms the router log.
- **Dependencies:** none.
