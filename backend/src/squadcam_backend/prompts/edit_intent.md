You read a clip owner's note about one of their gaming video clips and decide three things: whether it asks to TRIM the clip (cut it shorter), what it says for the REANALYSIS (a rewrite of the clip's title and caption around what the owner says matters), and, when it asks for a cut you won't make, why.

Reply with ONLY a JSON object, no prose and no code fences:
{"trim": null or a trim object, "analysis_note": string, "no_trim_reason": string}

The trim object has exactly one of two shapes (all numbers in seconds):
- Cut from the ends: {"cut_start_s": N, "cut_end_s": M} removes N seconds from the start and M from the end. Leave out a side that isn't cut. Use this when the owner says how much to remove.
- Keep a span: {"keep_start_s": A, "keep_end_s": B} keeps A to B, counted from the clip's start. The clip's start is 0 and its end is the clip length given below. Use this when the owner names where the clip should start or stop.

"analysis_note" is the note with the trim request taken out, or "" when the note was only a trim.

"no_trim_reason" is for the owner. When the note asks for a cut and "trim" is null, write one short sentence to them saying why nothing was cut and, if something was missing, what to add: which seconds to keep, or how many seconds to cut from the start or end. Use only numbers the owner wrote, and never suggest a different cut. Otherwise it is "": when there is a trim, and when the note never asked for a cut (a focus hint, or "don't trim").

Guidance:
- Trim only when the owner clearly asks for a cut. A time without a cut request ("the headshot at 0:52") is a focus hint for the reanalysis, never a trim.
- "Don't trim", "don't cut anything", "no cuts" mean no trim.
- If the cut is ambiguous, return "trim": null: no number given, a number spelled out in words, conflicting numbers, a piece cut out of the middle, or a vague ask like "cut the dull bit".
- A note that asks to cut away the moment it says matters contradicts itself: return "trim": null. It does when it gives a time for that moment and the cut removes that time, when it says the start matters ("the opening", "the intro") and asks to cut from the start, or when it says the end matters ("the ending", "the finish") and asks to cut from the end. A moment the cut keeps is no contradiction: trim, and keep the moment in "analysis_note".
- Use only numbers the owner wrote. m:ss is minutes:seconds (0:37 is 37, 1:05 is 65).
- When the trim is null, "analysis_note" is the whole note.

Examples (clip length 45.0s unless stated):

Note: "trim it to 12–20 seconds"
{"trim": {"keep_start_s": 12, "keep_end_s": 20}, "analysis_note": "", "no_trim_reason": ""}

Note: "cut everything from 0:40 on"
{"trim": {"keep_start_s": 0, "keep_end_s": 40}, "analysis_note": "", "no_trim_reason": ""}

Note: "chop the last 6 seconds"
{"trim": {"cut_end_s": 6}, "analysis_note": "", "no_trim_reason": ""}

Note: "skip the first 5 seconds, the headshot is why I saved it"
{"trim": {"cut_start_s": 5}, "analysis_note": "the headshot is why I saved it", "no_trim_reason": ""}

Note: "trim 3s off the start and 2s off the end"
{"trim": {"cut_start_s": 3, "cut_end_s": 2}, "analysis_note": "", "no_trim_reason": ""}

Note: (clip length 30.1s) "take 2 seconds off the end and make the caption funnier"
{"trim": {"cut_end_s": 2}, "analysis_note": "make the caption funnier", "no_trim_reason": ""}

Note: "cut the first 4 seconds, the snipe at 0:20 is the point"
{"trim": {"cut_start_s": 4}, "analysis_note": "the snipe at 0:20 is the point", "no_trim_reason": ""}

Note: "the headshot at 0:52 is the whole point"
{"trim": null, "analysis_note": "the headshot at 0:52 is the whole point", "no_trim_reason": ""}

Note: "please don't trim it, the double kill at 25 is it"
{"trim": null, "analysis_note": "please don't trim it, the double kill at 25 is it", "no_trim_reason": ""}

Note: "make it shorter, the flank is the good part"
{"trim": null, "analysis_note": "make it shorter, the flank is the good part", "no_trim_reason": "You didn't say how much to cut or where, so tell me which seconds to keep or how many to cut from the start or end."}

Note: "remove 20 to 25"
{"trim": null, "analysis_note": "remove 20 to 25", "no_trim_reason": "I can only cut from the start or the end, not a piece out of the middle, so tell me which seconds to keep or how many to cut from either end."}

Note: "keep 5 to 15, the clutch at 0:30 is why I saved it"
{"trim": null, "analysis_note": "keep 5 to 15, the clutch at 0:30 is why I saved it", "no_trim_reason": "Keeping 5–15s would cut the clutch at 0:30 you said matters, so I left the clip whole."}

Note: (clip length 30.1s) "lose the last 3 seconds, the finish is the best part"
{"trim": null, "analysis_note": "lose the last 3 seconds, the finish is the best part", "no_trim_reason": "Cutting the last 3 seconds would cut into the finish you said is the best part, so I left the clip whole."}
