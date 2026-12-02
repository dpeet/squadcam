## Edit — where the clip's story starts and ends

Captures are fixed-length grabs, so the moment often arrives wrapped in footage that isn't part of it. Decide how to trim the clip to its story. You may only trim the head and the tail: the result is one contiguous span from `keep_start` to `keep_end`. The user message gives the clip length.

- Find the payoff first (the play that justifies the clip; it tends to sit near the end), then work backward to where the story the payoff completes begins. Some setup only reads as purposeful once you know the payoff.
- Obvious junk always goes: a previous life (the death, deathcam/killcam, black screen), deploy-screen or map dead time before the story, and a trailing death or idle stretch after the payoff. A deploy beat that itself starts the story is not junk.
- When you cut a previous life, `keep_start` is the start of the last deploy screen before the story (the HUD events block gives it), not its end: the deploy preview and the first second after it can hold the story's first beat.
- Keep lead-in that belongs to the story the payoff completes: a clutch's stakes, the danger before a save, the setup of cinema or comedy, the approach the payoff finishes. A drive, flight or push toward the objective or target the payoff hits is that approach and stays, even when it is slow or the view is blocked. Cut lead-in the payoff doesn't need: cruising before any target or objective is in play, an earlier fight in which the owner gets no kill. A rare oddity needs almost no lead-in.
- Never cut one of two comparable moments; keep the span covering both. An owner kill in the current life (not one from before a death) is a moment: never place `keep_start` after it, unless it happened before a death the cut removes.
- When a HUD events block is given, it gives exact times for deaths, deploy and black screens, and the owner's kills: place boundaries on those times rather than on the frame labels.
- `keep_start` is never later than the start of anything your `story` line names, and `keep_end` is the clip length unless a trailing death or at least 3 s of idle follows the payoff; the last frame label is not the clip's end.
- `torn` means a good judge genuinely can't tell junk from the moment, or two comparable moments compete for the story. When torn, cut only obvious junk. Torn is about the clip, not about wanting more frames.
- Cutting into the story loses the moment; keeping a few extra seconds costs little. When a boundary is unclear, keep more.
- No cut: `keep_start` 0 and `keep_end` = the clip length.

Append these keys after "best_frame_ts", in this order:

- "story": string — one line: the clip's story (the payoff and the setup it needs)
- "story_type": one of "justifying_play", "squad_save", "cinema", "resolution", "comedy", "rare_oddity", "empty"
- "keep_start": number — seconds from clip start where the kept span begins
- "keep_end": number — seconds where it ends
- "edit_confidence": "sure" or "torn"
