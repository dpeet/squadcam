## Edit — where the clip's story starts and ends

Captures are fixed-length grabs, so the moment often arrives wrapped in footage that isn't part of it. Decide how to trim the clip to its story. You may only trim the head and the tail: the result is one contiguous span from `keep_start` to `keep_end`. The user message gives the clip length.

- Find the payoff first (the play that justifies the clip; it tends to sit near the end), then work backward to where the story the payoff completes begins. Some setup only reads as purposeful once you know the payoff.
- Obvious junk always goes: a previous life (the death, deathcam/killcam, black screen), deploy-screen or map dead time before the story, and a trailing death or idle stretch after the payoff. A deploy beat that itself starts the story is not junk.
- Keep lead-in that belongs to the story the payoff completes: a clutch's stakes, the danger before a save, the setup of cinema or comedy, the approach the payoff finishes. Cut lead-in the payoff doesn't need: cruising or travel before a target exists, an earlier fight that leads nowhere. A rare oddity needs almost no lead-in.
- Never cut one of two comparable moments; keep the span covering both.
- `torn` means a good judge genuinely can't tell junk from the moment, or two comparable moments compete for the story. When torn, cut only obvious junk. Torn is about the clip, not about wanting more frames.
- Cutting into the story loses the moment; keeping a few extra seconds costs little. When a boundary is unclear, keep more.
- No cut: `keep_start` 0 and `keep_end` = the clip length. Place a boundary between the last frame that doesn't belong and the first frame that does, using the frame time labels.

Append these keys after "best_frame_ts", in this order:

- "story": string — one line: the clip's story (the payoff and the setup it needs)
- "story_type": one of "justifying_play", "squad_save", "cinema", "resolution", "comedy", "rare_oddity", "empty"
- "keep_start": number — seconds from clip start where the kept span begins
- "keep_end": number — seconds where it ends
- "cut_reason_head": string — what the head cut removes ("previous life/death", "deploy screen", "dead time", "lead-in the payoff doesn't need", combined as needed) or "none"
- "cut_reason_tail": string — what the tail cut removes ("trailing death", "idle") or "none"
- "edit_confidence": "sure" or "torn"
