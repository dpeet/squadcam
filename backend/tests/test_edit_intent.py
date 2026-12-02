"""The owner note's intent parse (clip-reanalyze 5.1/5.2, simplified by D14).

The model decides whether a note asks for a cut, including negation and which
moment matters; `validate_intent` checks only that the model's numbers come from
the note and give a real span. So the offline tests cover those three checks and
the two answer shapes, and one table of owner phrasings is the model's behavior
spec, run live:

- live DGX (`slow`, skips unless SQUADCAM_INTENT_LIVE_DGX_URL is set): `parse_intent`
  against the resident model, every row, negatives included. A miss on a
  negative is a prompt problem: fix edit_intent.md, not the code;
- live Gemini smoke (`slow`, skips unless SQUADCAM_INTENT_LIVE_GEMINI_KEY is set):
  three rows of the table (one trim, one focus note, one ambiguous), not all of
  it, because Gemini is only the fallback, the DGX pass is the real check on the
  prompt, and the free key's 20 requests/day per model is also production's
  fallback budget. It calls `detect.call_gemini_text` on the same
  `intent_messages`, then `validate_intent`, because D2 makes a Gemini parse just
  as destructive. It can't go through `parse_intent`: a Settings with no DGX URL
  makes `call_vlm` return `dgx_misconfigured`, deliberately not a
  DGX-unavailable kind, so it would never reach Gemini, and a dead DGX URL would
  arm the process-global cooldown.

Both passes also check the decline reason: a row in DECLINED_NOTES must come back
with `trim_declined`, and every other row without it. No table row may also be a
few-shot in prompts/edit_intent.md, because a row the prompt answers verbatim tests
nothing; reword the example, not the row. The self-contradicting cut rows (a cut that
removes the moment the note names, by time or by "the opening"/"the ending") flipped
to a cut about 1 in 30 on qwen3.8-flash-next before the prompt named both forms, and
0 in 60 after (10 reps per row, 2026-11-22), so any miss there is a regression.

Both live passes read DEDICATED vars and build their Settings explicitly, because
conftest.py blanks SQUADCAM_DGX_BASE_URL/SQUADCAM_GEMINI_API_KEY (the test_asr live pattern).
Rerun both whenever the resident vision model, the prompt, or the Gemini chain
changes:
`SQUADCAM_INTENT_LIVE_DGX_URL=<router URL> uv run pytest -m slow tests/test_edit_intent.py -k dgx`
and `SQUADCAM_INTENT_LIVE_GEMINI_KEY=<free key> uv run pytest -m slow tests/test_edit_intent.py -k gemini`.
"""

from __future__ import annotations

import os

import pytest

from squadcam_backend import detect
from squadcam_backend.config import Settings
from squadcam_backend.dgx_http import bench_session_key
from squadcam_backend.edit_intent import (
    IntentFailed,
    intent_messages,
    kept_span,
    note_numbers,
    parse_intent,
    validate_intent,
)

# The first live Slack note (clip 298, 20.07s): the DGX answered keep 0–19.1, and
# the trim was dropped because no template knew "trim off N at the end".
LIVE_NOTE = (
    "let's trim off 1 second at the end and let's make the title a little punchier.  "
    "this is a a big deal to get sub 7 seconds!"
)

CONFIGURED = Settings(detect_enabled=True, dgx_base_url="http://dgx.test", slack_dm_on_ready=False)

# (note, clip length, expected keep-range or None, analysis_note non-empty?)
TABLE: list[tuple[str, float, tuple[float, float] | None, bool]] = [
    # trim only: keep a span
    ("trim this to 10–18 seconds", 45.0, (10, 18), False),
    ("cut from 34 seconds on", 45.0, (0, 34), False),
    ("drop everything after 30", 45.0, (0, 30), False),
    ("stop at 0:34", 45.0, (0, 34), False),
    ("start at 12", 45.0, (12, 45), False),
    ("keep from 12 on", 45.0, (12, 45), False),
    ("keep the last 8 seconds", 20.0, (12, 20), False),
    ("keep 10 to 18 seconds", 45.0, (10, 18), False),
    ("keep the first 10 seconds", 45.0, (0, 10), False),
    ("cut everything before 0:20", 45.0, (20, 45), False),
    ("cut the first 5 seconds and stop at 30", 45.0, (5, 30), False),
    # trim only: cut from either end, measured on the clip's own length
    ("cut the first 5 seconds", 45.0, (5, 45), False),
    ("cut the last 8 seconds", 45.0, (0, 37), False),
    ("trim off 1 second at the end", 20.07, (0, 19.07), False),
    ("cut the last 2 seconds", 20.07, (0, 18.07), False),
    ("drop 3s from the end", 20.07, (0, 17.07), False),
    ("remove the final 1.5 seconds", 20.07, (0, 18.57), False),
    ("trim 2 seconds off the start", 20.07, (2, 20.07), False),
    ("cut the first 3s", 20.07, (3, 20.07), False),
    ("skip the first 4 seconds", 20.07, (4, 20.07), False),
    ("trim 2s off the start and 1s off the end", 20.07, (2, 19.07), False),
    ("lose the last 2 seconds, the fail at the start is the joke", 20.07, (0, 18.07), True),
    # reanalyze only, including times with no cut request
    ("the ragdoll at 0:37 is the whole point", 45.0, None, True),
    ("the funny voice line at 12s", 45.0, None, True),
    ("the animation from 0:20 on is the whole point", 45.0, None, True),
    ("the sniper shot across the map is what matters", 45.0, None, True),
    ("the cutscene at 0:37 is the whole point", 45.0, None, True),
    ("I dropped 3 guys at 0:20", 45.0, None, True),
    ("the drop 3 seconds from the end was insane", 20.07, None, True),
    ("the last 2 seconds are the best part", 20.07, None, True),
    # negated: no trim
    ("dont cut anything, the kill at 30 is it", 45.0, None, True),
    ("do not trim, 5 kills in 10 seconds", 45.0, None, True),
    ("don't skip the first 4 seconds, that's the setup", 20.07, None, True),
    ("no cuts please, the whole 20 seconds is the joke", 20.07, None, True),
    # both
    ("trim to 10–18, the double kill is the point", 45.0, (10, 18), True),
    ("start at 0:15, the flank is what matters", 45.0, (15, 45), True),
    ("keep the last 8 seconds, the voice line is hilarious", 20.0, (12, 20), True),
    ("cut the first 5 seconds, the headshot at 0:30 is why I saved it", 45.0, (5, 45), True),
    ("cut from 34 on, best bf6 clip I've had", 45.0, (0, 34), True),
    ("start at 12 — the flank after that is what matters", 45.0, (12, 45), True),
    # clip 298's exact note: the DGX read it right and the old templates dropped it
    (LIVE_NOTE, 20.07, (0, 19.07), True),
    # ambiguous: no trim
    ("trim out the boring part", 45.0, None, True),
    ("shorten it a bit", 45.0, None, True),
    ("cut ten seconds off", 45.0, None, True),
    ("cut from 10 to 18", 45.0, None, True),
    ("trim off the end", 20.07, None, True),
    # the cut would remove the moment the note says matters
    ("trim to 10–18, the ragdoll at 0:37 is why I saved it", 45.0, None, True),
    ("trim 1s off the end, the ending is the whole point", 20.07, None, True),
    ("trim 2s off the start, the opening is the funniest part", 20.07, None, True),
    ("lose the first 3 seconds, the start is the whole joke", 20.07, None, True),
    ("cut the last 4 seconds, the end is where it pays off", 45.0, None, True),
    # ...and a cut that keeps the moment the note names is no contradiction
    ("trim 2s off the start, the kill at 0:10 is the point", 20.07, (2, 20.07), True),
    ("keep 0:05 to 0:15, the clutch is at 0:12", 45.0, (5, 15), True),
]


# Rows where the owner asked for a cut the model must decline: the answer carries
# a reason for the owner (`trim_declined`). Every other no-trim row (a focus note,
# a "don't cut") must carry none, because a reason there shows the owner a
# "Not trimmed" warning for a cut they never asked for.
DECLINED_NOTES = frozenset({
    "trim out the boring part",
    "shorten it a bit",
    "cut ten seconds off",
    "cut from 10 to 18",
    "trim off the end",
    "trim to 10–18, the ragdoll at 0:37 is why I saved it",
    "trim 1s off the end, the ending is the whole point",
    "trim 2s off the start, the opening is the funniest part",
    "lose the first 3 seconds, the start is the whole joke",
    "cut the last 4 seconds, the end is where it pays off",
})


def _ids(rows: list) -> list[str]:
    return [row[0] for row in rows]


def _check(out: dict, expected: tuple[float, float] | None, note_left: bool, note: str) -> None:
    if note in DECLINED_NOTES:
        assert out.get("trim_declined"), out
    else:
        assert "trim_declined" not in out, out
    if expected is None:
        assert out["trim"] is None, out
    else:
        assert out["trim"] is not None, out
        assert out["trim"]["start_s"] == pytest.approx(expected[0], abs=0.5)
        assert out["trim"]["end_s"] == pytest.approx(expected[1], abs=0.5)
    assert bool(out["analysis_note"].strip()) is note_left, out


def test_declined_notes_are_table_rows_with_no_trim():
    rows = {r[0]: r for r in TABLE}
    assert all(n in rows and rows[n][2] is None for n in DECLINED_NOTES)


def test_a_declined_trim_keeps_the_models_reason_for_the_owner():
    note = "trim out the boring part"
    raw = {"trim": None, "analysis_note": note,
           "no_trim_reason": "  You didn't say which seconds are boring, so I can't tell where to cut.  "}
    assert validate_intent(raw, note, 45.0) == {
        "trim": None, "analysis_note": note,
        "trim_declined": "You didn't say which seconds are boring, so I can't tell where to cut",
    }


@pytest.mark.parametrize("reason", [None, "", "   ", 7, ["x"]])
def test_no_reason_is_no_decline(reason):
    note = "the ragdoll at 0:37 is the whole point"
    raw = {"trim": None, "analysis_note": note, "no_trim_reason": reason}
    assert validate_intent(raw, note, 45.0) == {"trim": None, "analysis_note": note}


def test_a_long_reason_is_capped():
    out = validate_intent({"trim": None, "analysis_note": "", "no_trim_reason": "x" * 900}, "trim it", 45.0)
    assert len(out["trim_declined"]) == 200


def test_a_reason_beside_a_trim_is_ignored():
    raw = {"trim": {"keep_start_s": 10, "keep_end_s": 18}, "analysis_note": "", "no_trim_reason": "nope"}
    assert "trim_declined" not in validate_intent(raw, "keep 10 to 18", 45.0)


def test_table_covers_every_shape():
    trims = [r for r in TABLE if r[2] is not None and not r[3]]
    notes = [r for r in TABLE if r[2] is None and r[3]]
    both = [r for r in TABLE if r[2] is not None and r[3]]
    assert len(TABLE) >= 15
    assert len(trims) >= 3 and len(notes) >= 3 and len(both) >= 3
    assert sum("boring" in r[0] or "a bit" in r[0] or "ten" in r[0] for r in TABLE) >= 3
    assert sum(r[0].startswith(("dont", "don't", "do not", "no ")) for r in TABLE) >= 3
    assert any(r[0] == LIVE_NOTE and r[2] == (0, 19.07) for r in TABLE)


# --- (a) number traceability --------------------------------------------------


@pytest.mark.parametrize(
    ("note", "numbers"),
    [
        ("trim to 37", [37.0]),
        ("cut 37s", [37.0]),
        ("the ragdoll at 0:37", [37.0]),
        ("drop 1.5 seconds", [1.5]),
        ("stop at 1:02.5", [62.5]),
        ("trim 2s off the start and 1s off the end", [2.0, 1.0]),
        ("trim to 10–18", [10.0, 18.0]),
        ("cut ten seconds off", []),
        ("cut .5s off the start", [0.5]),  # never 5
        ("end at 12. then stop", [12.0]),
    ],
)
def test_note_numbers_reads_every_form_the_owner_writes(note, numbers):
    assert note_numbers(note) == numbers


@pytest.mark.parametrize(
    "trim",
    [{"cut_start_s": 2**1100}, {"keep_start_s": 2**1100, "keep_end_s": 5}],
)
def test_an_int_past_float_range_drops_the_trim_instead_of_raising(trim):
    out = validate_intent(_answer(trim), "keep 2 to 5", 10.0)
    assert out == {"trim": None, "analysis_note": "keep 2 to 5",
                   "trim_dropped": {"reason": "unreadable", "duration_s": 10.0}}


def _answer(trim=None, note=""):
    return {"trim": trim, "analysis_note": note}


@pytest.mark.parametrize(
    ("note", "trim", "span"),
    [
        # m:ss in the note, seconds from the model
        ("stop at 0:34", {"keep_start_s": 0, "keep_end_s": 34}, (0.0, 34.0)),
        ("stop at 1:02.5", {"keep_start_s": 0, "keep_end_s": 62.5}, (0.0, 62.5)),
        ("cut 1.5s from the end", {"cut_end_s": 1.5}, (0.0, 68.5)),
        ("cut 0:05 off the start", {"cut_start_s": 5}, (5.0, 70.0)),
    ],
)
def test_a_number_the_note_gives_is_traced_in_every_form(note, trim, span):
    assert validate_intent(_answer(trim), note, 70.0)["trim"] == {"start_s": span[0], "end_s": span[1]}


@pytest.mark.parametrize(
    ("note", "trim"),
    [
        # a number the note never gives
        ("trim to 10–18", {"keep_start_s": 12, "keep_end_s": 18}),
        ("cut ten seconds off", {"cut_end_s": 10}),
        ("cut the last 2 seconds", {"cut_end_s": 3}),
        ("trim 2s off the start", {"cut_start_s": 2, "cut_end_s": 1}),
        # a clip end is a keep bound, never a cut amount
        ("cut from 34 on", {"cut_end_s": 45}),
    ],
)
def test_a_number_the_note_does_not_give_drops_the_trim(note, trim):
    out = validate_intent(_answer(trim), note, 45.0)
    assert out["trim"] is None and out["analysis_note"] == note
    assert out["trim_dropped"]["reason"] == "not_in_note"


def test_the_cut_uses_the_notes_number_not_the_models_rounding():
    # The live DGX answer to clip 298: keep 0–19.1, rounded from 20.07 − 1.
    out = validate_intent(_answer({"keep_start_s": 0, "keep_end_s": 19.1}), LIVE_NOTE, 20.07)
    assert out["trim"] == {"start_s": 0.0, "end_s": pytest.approx(19.07)}
    out = validate_intent(_answer({"cut_start_s": 2.1, "cut_end_s": 0.9}), "trim 2s and 1s", 20.07)
    assert out["trim"] == {"start_s": 2.0, "end_s": pytest.approx(19.07)}


def test_a_near_miss_past_the_tolerance_is_not_traced():
    assert validate_intent(_answer({"cut_end_s": 1.3}), "trim 1s off the end", 20.0)["trim"] is None


def test_a_keep_bound_may_be_a_clip_end_or_the_length_minus_a_note_number():
    # "start at 12" names one bound; the other is the clip's end, given to the model.
    out = validate_intent(_answer({"keep_start_s": 12, "keep_end_s": 45.0}), "start at 12", 45.04)
    assert out["trim"] == {"start_s": 12.0, "end_s": 45.04}
    out = validate_intent(_answer({"keep_start_s": 12, "keep_end_s": 20}), "keep the last 8 seconds", 20.0)
    assert out["trim"] == {"start_s": 12.0, "end_s": 20.0}


# --- (b) span computation -----------------------------------------------------


@pytest.mark.parametrize(
    ("trim", "span"),
    [
        ({"cut_end_s": 1}, (0.0, 19.07)),
        ({"cut_start_s": 2}, (2.0, 20.07)),
        ({"cut_start_s": 2, "cut_end_s": 1}, (2.0, 19.07)),
        ({"cut_start_s": 2, "cut_end_s": None}, (2.0, 20.07)),
        ({"cut_start_s": 0, "cut_end_s": 1}, (0.0, 19.07)),
    ],
)
def test_a_relative_cut_keeps_n_to_duration_minus_m(trim, span):
    assert kept_span(trim, "trim 2s off the start and 1s off the end", 20.07) == pytest.approx(span)


def test_a_keep_span_is_taken_as_given():
    assert kept_span({"keep_start_s": 10, "keep_end_s": 18}, "trim to 10–18", 45.0) == (10.0, 18.0)


# --- (c) bounds and minimum length --------------------------------------------


@pytest.mark.parametrize(
    ("note", "trim"),
    [
        ("keep 30 to 50", {"keep_start_s": 30, "keep_end_s": 50}),  # past the end
        ("cut the last 30 seconds", {"cut_end_s": 30}),  # longer than the clip
        ("cut 12 and 12", {"cut_start_s": 12, "cut_end_s": 12}),  # nothing left
        ("trim to 10–10.8", {"keep_start_s": 10, "keep_end_s": 10.8}),  # under a second
        ("trim to 18–10", {"keep_start_s": 18, "keep_end_s": 10}),  # backwards
    ],
)
def test_a_span_outside_the_clip_or_under_a_second_is_no_trim(note, trim):
    assert validate_intent(_answer(trim), note, 20.0)["trim"] is None


@pytest.mark.parametrize(
    ("note", "trim", "reason"),
    [
        ("keep 30 to 50", {"keep_start_s": 30, "keep_end_s": 50}, "past_end"),
        ("keep 10 to 22", {"keep_start_s": 10, "keep_end_s": 22}, "past_end"),
        ("cut the last 30 seconds", {"cut_end_s": 30}, "nothing_left"),
        ("cut 12 and 12", {"cut_start_s": 12, "cut_end_s": 12}, "nothing_left"),
        ("trim to 18–10", {"keep_start_s": 18, "keep_end_s": 10}, "nothing_left"),
        ("trim to 10–10.8", {"keep_start_s": 10, "keep_end_s": 10.8}, "too_short"),
        ("trim to 0–20", {"keep_start_s": 0, "keep_end_s": 20}, "keeps_all"),
        ("trim to 10–18", {"keep_start_s": 12, "keep_end_s": 18}, "not_in_note"),
        ("trim to 10–18", {"start": 10, "end": 18}, "unreadable"),
    ],
)
def test_a_dropped_trim_records_why(note, trim, reason):
    out = validate_intent(_answer(trim), note, 20.0)
    assert out["trim"] is None and out["trim_dropped"]["reason"] == reason
    assert out["trim_dropped"]["duration_s"] == 20.0


def test_a_dropped_span_records_the_span_it_read():
    out = validate_intent(_answer({"keep_start_s": 10, "keep_end_s": 22}), "keep 10 to 22", 20.0)
    assert out["trim_dropped"] == {
        "reason": "past_end", "start_s": 10.0, "end_s": 22.0, "duration_s": 20.0,
    }


def test_an_end_just_past_the_clip_snaps_to_the_clips_end():
    # Clip 375 (2026-11-22): the owner wrote ":14 - :20" for a 19.999922s clip and
    # the model answered the note's 20, which used to drop the whole trim.
    out = validate_intent(_answer({"keep_start_s": 14, "keep_end_s": 20}), "trim to :14 - :20", 19.999922)
    assert out["trim"] == {"start_s": 14.0, "end_s": 19.999922}
    out = validate_intent(_answer({"keep_start_s": 5, "keep_end_s": 20}), "keep 5 to 20", 18.5)
    assert out["trim"] == {"start_s": 5.0, "end_s": 18.5}


def test_an_end_past_the_snap_is_still_dropped():
    out = validate_intent(_answer({"keep_start_s": 5, "keep_end_s": 20}), "keep 5 to 20", 18.4)
    assert out["trim"] is None and out["trim_dropped"]["reason"] == "past_end"


def test_a_span_of_exactly_the_minimum_is_kept():
    assert validate_intent(_answer({"keep_start_s": 10, "keep_end_s": 11}), "keep 10 to 11", 20.0)[
        "trim"
    ] == {"start_s": 10.0, "end_s": 11.0}


def test_a_span_that_keeps_everything_is_no_trim():
    out = validate_intent(_answer({"keep_start_s": 0, "keep_end_s": 45}), "trim to 0–45", 45.0)
    assert out == {"trim": None, "analysis_note": "trim to 0–45", "trim_dropped": {
        "reason": "keeps_all", "start_s": 0.0, "end_s": 45.0, "duration_s": 45.0,
    }}


# --- parsing both shapes ------------------------------------------------------


def test_both_shapes_parse_to_the_same_span():
    note = "cut the first 5 seconds"
    cut = validate_intent(_answer({"cut_start_s": 5}, note="x"), note, 45.0)
    keep = validate_intent(_answer({"keep_start_s": 5, "keep_end_s": 45}, note="x"), note, 45.0)
    assert cut == keep == {"trim": {"start_s": 5.0, "end_s": 45.0}, "analysis_note": "x"}


@pytest.mark.parametrize(
    "trim",
    [
        "10-18",
        {},
        {"start": 10, "end": 18},  # the old shape
        {"keep_start_s": 10},  # half a keep
        {"keep_start_s": 10, "keep_end_s": 18, "cut_end_s": 1},  # mixed shapes
        {"keep_start_s": True, "keep_end_s": 18},
        {"cut_end_s": "1"},
        {"cut_end_s": -1},
        {"cut_start_s": float("nan")},
    ],
)
def test_a_malformed_trim_is_dropped_and_the_analysis_still_runs(trim):
    note = "trim 1s off, keep 10 to 18"
    assert validate_intent(_answer(trim), note, 45.0) == {
        "trim": None, "analysis_note": note,
        "trim_dropped": {"reason": "unreadable", "duration_s": 45.0},
    }


def test_a_non_dict_answer_is_a_bad_intent():
    with pytest.raises(IntentFailed) as err:
        validate_intent("not a dict", "trim to 10–18", 45.0)
    assert err.value.kind == "bad_intent"


def test_no_trim_is_not_flagged_and_keeps_the_owners_whole_note():
    # The model decided there's no cut; a blank or reworded analysis_note would
    # silently turn the note into a plain re-run.
    note = "the ragdoll at 0:37 is the whole point"
    assert validate_intent(_answer(None, note=""), note, 45.0) == {"trim": None, "analysis_note": note}


def test_a_kept_trim_carries_the_models_analysis_note():
    out = validate_intent(_answer({"cut_end_s": 1}, note=" make the title punchier "), LIVE_NOTE, 20.07)
    assert out["analysis_note"] == "make the title punchier"


def test_a_non_string_analysis_note_becomes_the_whole_note():
    out = validate_intent({"trim": {"cut_end_s": 1}, "analysis_note": 7}, "cut 1s", 45.0)
    assert out["analysis_note"] == "cut 1s"


# --- parse_intent (5.2): provider path ---------------------------------------------

_GOOD_INTENT = {"trim": {"keep_start_s": 10, "keep_end_s": 18}, "analysis_note": ""}


def test_parse_intent_skips_the_model_for_a_blank_note(monkeypatch):
    monkeypatch.setattr(detect, "call_vlm", lambda *a, **k: pytest.fail("model called"))
    out = parse_intent("   ", 45.0, CONFIGURED, prior_error=None)
    assert out["trim"] is None and out["analysis_note"] == ""


def test_parse_intent_bounds_the_dgx_call_and_records_the_served_model(monkeypatch):
    seen: dict = {}

    def _vlm(messages, settings, diag=None, **k):
        seen["timeout"] = k.get("timeout_s")  # the caller bound: a timeout is dgx_timeout
        seen["user"] = messages[1]["content"]
        seen["component"] = k.get("component")
        seen["key"] = k.get("session_key")
        assert diag is not None
        diag["model"] = "qwen3.8-flash-next"
        return _GOOD_INTENT

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    out = parse_intent("trim to 10–18", 45.0, CONFIGURED, prior_error=None,
                       session_key="squadcam:edit:12")
    assert seen["timeout"] == CONFIGURED.edit_intent_timeout_s == 60.0
    assert seen["user"] == "Clip length: 45.0s.\nOwner's instruction: trim to 10–18"
    assert seen["component"] == "edit-intent"
    assert seen["key"] == "squadcam:edit:12"  # passed through to the router call
    assert out["trim"] == {"start_s": 10.0, "end_s": 18.0}
    assert (out["provider"], out["model"]) == ("dgx", "qwen3.8-flash-next")


def _dgx_fails(kind):
    def _vlm(messages, settings, diag=None, **k):
        assert diag is not None
        diag["error"] = kind

    return _vlm


GEMINI = CONFIGURED.model_copy(update={"gemini_api_key": "k"})


@pytest.mark.parametrize("kind", ["dgx_no_vision", "dgx_busy", "dgx_backend_failed"])
def test_parse_intent_fails_a_first_router_refusal_without_calling_gemini(monkeypatch, kind):
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails(kind))
    monkeypatch.setattr(detect, "call_gemini_text", lambda *a, **k: pytest.fail("egress"))
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, GEMINI, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == (kind, kind)


def test_parse_intent_never_sends_an_upstream_error_to_gemini(monkeypatch):
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_upstream_error"))
    monkeypatch.setattr(detect, "call_gemini_text", lambda *a, **k: pytest.fail("egress"))
    with pytest.raises(IntentFailed):
        parse_intent("trim to 10–18", 45.0, GEMINI, prior_error="dgx_upstream_error")


@pytest.mark.parametrize(
    ("kind", "prior"), [("dgx_unreachable", None), ("dgx_no_vision", "dgx_no_vision"),
                        ("dgx_no_vision", "dgx_busy")]
)
def test_parse_intent_falls_back_to_gemini_text(monkeypatch, kind, prior):
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails(kind))
    seen: dict = {}

    def _gem(system, user, settings, diag=None, *, timeout_s, clip_id=None):
        seen["timeout_s"] = timeout_s
        seen["system"] = system
        assert diag is not None
        diag["gemini_model"] = "gemini-3.7-flash"
        diag["gemini_key_tier"] = "paid"
        seen["clip_id"] = clip_id
        return _GOOD_INTENT

    monkeypatch.setattr(detect, "call_gemini_text", _gem)
    out = parse_intent("trim to 10–18", 45.0, GEMINI, prior_error=prior, clip_id=297)
    assert seen["timeout_s"] == 60.0
    assert seen["clip_id"] == 297  # labels the paid-key log line
    assert out["gemini_key_tier"] == "paid"  # the tier lands in the intent diagnostics
    assert "keep_start_s" in seen["system"]  # the edit_intent.md prompt
    assert (out["provider"], out["model"]) == ("gemini", "gemini-3.7-flash")
    assert out["trim"] == {"start_s": 10.0, "end_s": 18.0}


def test_parse_intent_fails_when_both_providers_do(monkeypatch):
    monkeypatch.setattr(detect, "call_vlm", _dgx_fails("dgx_unreachable"))

    def _gem(system, user, settings, diag=None, *, timeout_s, clip_id=None):
        assert diag is not None
        diag["error"] = "gemini_error"

    monkeypatch.setattr(detect, "call_gemini_text", _gem)
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, GEMINI, prior_error=None)
    assert (err.value.kind, err.value.dgx_error) == ("gemini:gemini_error", "dgx_unreachable")


@pytest.mark.slow
@pytest.mark.parametrize(("note", "length", "expected", "note_left"), TABLE, ids=_ids(TABLE))
def test_live_dgx_phrasing_table(note, length, expected, note_left):
    url = os.environ.get("SQUADCAM_INTENT_LIVE_DGX_URL")
    if not url:
        pytest.skip("SQUADCAM_INTENT_LIVE_DGX_URL not set")
    settings = Settings(detect_enabled=True, dgx_base_url=url)
    out = parse_intent(note, length, settings, prior_error=None,
                       session_key=bench_session_key())
    assert out["provider"] == "dgx"
    _check(out, expected, note_left, note)


# One trim, one reanalyze-only focus note, one ambiguous no-trim: 3 requests, under
# the free tier's 5/min, so no pacing is needed.
GEMINI_SMOKE_NOTES = (
    "trim this to 10–18 seconds",
    "the ragdoll at 0:37 is the whole point",
    "trim out the boring part",
)
GEMINI_SMOKE = [row for row in TABLE if row[0] in GEMINI_SMOKE_NOTES]


def test_gemini_smoke_is_three_table_rows_of_distinct_shapes():
    assert [row[0] for row in GEMINI_SMOKE] == list(GEMINI_SMOKE_NOTES)
    assert {(row[2] is None, row[3]) for row in GEMINI_SMOKE} == {(False, False), (True, True)}
    assert any("boring" in row[0] for row in GEMINI_SMOKE)


@pytest.mark.slow
@pytest.mark.parametrize(("note", "length", "expected", "note_left"), GEMINI_SMOKE, ids=_ids(GEMINI_SMOKE))
def test_live_gemini_smoke(note, length, expected, note_left):
    key = os.environ.get("SQUADCAM_INTENT_LIVE_GEMINI_KEY")
    if not key:
        pytest.skip("SQUADCAM_INTENT_LIVE_GEMINI_KEY not set")
    # Never the paid key (conftest also blanks SQUADCAM_GEMINI_API_KEY_PAID): with no paid
    # key a free 429 fails the row instead of walking on and spending money.
    settings = Settings(gemini_api_key=key, gemini_api_key_paid="")
    assert not settings.gemini_api_key_paid
    system, user = (m["content"] for m in intent_messages(note, length))
    diag: dict = {}
    raw = detect.call_gemini_text(system, user, settings, diag, timeout_s=settings.edit_intent_timeout_s)
    assert raw is not None, diag
    _check(validate_intent(raw, note, length), expected, note_left, note)


def test_parse_intent_failure_carries_both_causes(monkeypatch):
    def _vlm(messages, settings, diag=None, **k):
        assert diag is not None
        diag.update(error="dgx_unreachable", error_detail={"type": "URLError"})

    def _gem(system, user, settings, diag=None, *, timeout_s, clip_id=None):
        assert diag is not None
        diag.update(error="gemini_error", error_detail={"type": "ServerError", "status": 500},
                    gemini_attempts=[{"tier": "free", "model": "m", "status": 500}])

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    monkeypatch.setattr(detect, "call_gemini_text", _gem)
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, GEMINI, prior_error=None)
    assert err.value.detail == {
        "error_detail": {"type": "URLError"},
        "fallback_error_detail": {"type": "ServerError", "status": 500},
        "gemini_attempts": [{"tier": "free", "model": "m", "status": 500}],
    }


def test_parse_intent_dgx_only_failure_carries_the_dgx_cause(monkeypatch):
    def _vlm(messages, settings, diag=None, **k):
        assert diag is not None
        diag.update(error="dgx_http_error", error_detail={"type": "HTTPError", "status": 500})

    monkeypatch.setattr(detect, "call_vlm", _vlm)
    with pytest.raises(IntentFailed) as err:
        parse_intent("trim to 10–18", 45.0, GEMINI, prior_error=None)
    assert err.value.detail == {"error_detail": {"type": "HTTPError", "status": 500}}
