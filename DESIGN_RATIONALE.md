# DESIGN_RATIONALE.md — Squadcam

Reasoning behind the non-obvious choices in `DESIGN.md`. Kept separate so the spec stays a clean set of constraints. Reference this when revisiting a decision, so a later session doesn't silently revert a deliberate call (Chesterton's fence). Dated; append revisions rather than rewriting history.

**Platform note:** This is a Vite + React + shadcn/ui + SCSS **web** app (desktop and mobile) — so, unlike a React Native system, real CSS units (`rem`, `%`, `clamp()`, `vh`), `clip-path`, and CSS custom properties are all available and used. Tokens are authored as `--sc-*` custom properties and bridged into shadcn's `--background`/`--primary`/… contract (dark values only).

**Section names** below track `DESIGN.md`'s canonical sections (Overview, Colors, Typography, Layout, Elevation & Depth, Shapes, Components, Do's and Don'ts) plus the trailing extras (Motion, Using This System, Design Voice).

---

## Format & container (2026-08-21)

- **Re-containered to the Google `design.md` spec, not the Impeccable/EXAMPLE format.** The first draft followed the example's prose-table structure; the user's linked source of truth is Google's `design.md` (typed YAML token frontmatter is *normative*, prose is context). So the file now leads with `---`-fenced frontmatter — `version: alpha`, `name`, `description`, and typed `colors` / `typography` / `rounded` / `spacing` / `components` groups — extracted from the same tables. **No visual decision changed**; this was a re-container + token extraction. Every palette hex, contrast value, rule, and voice line is identical to the first draft.
- **Hex as the token value, OKLCH kept in prose.** The spec recommends hex for tooling breadth; OKLCH stays in the Colors prose as the derivation source of truth. Prose uses descriptive names ("gold", "teal", "the navy field") that map to systematic token names, exactly as the spec sanctions.
- **Semantic token names over scale names.** Frontmatter uses `primary` / `primary-bright` / `surface-container-high` / `on-surface-muted` / `error` (aligned with the spec's recommended-token vocabulary) rather than the draft's `gold-400` / `surface-2` / `text-muted`. `primary` is the required color role (maps to the gold accent, `#EBB425`) — its absence is a `missing-primary` warning.
- **Every color token is referenced by a component** so none are orphaned (the `orphaned-tokens` rule is color-only). The base semantic colors that aren't text/fill colors (`success`/`error`/`warning`/`info` base, `primary-hairline`, `secondary-deep`) are referenced through legitimate atoms — status dots, hairlines, the co-op connector line — rather than invented references.
- **Canonical section order + trailing extras.** Sections were remapped to the spec's order: added **Overview** (from VISION), folded **Spacing into Layout**, split the draft's Visual Effects into **Elevation & Depth** (depth-via-lightness, shadows, the fenced glow) and **Shapes** (radius scale + hex/chamfer motif), and renamed **Guardrails → Do's and Don'ts**. Motion, Using This System, and Design Voice trail after Do's and Don'ts — the spec preserves unknown sections and `section-order` only orders the known ones.
- **Lint: clean.** `npx @google/design.md lint DESIGN.md` → 0 errors, 0 warnings, 1 info (token summary: 34 colors, 12 typography, 4 rounding, 12 spacing, 41 components). No `broken-ref`, `missing-primary`, `contrast-ratio`, `orphaned-tokens`, or `section-order` findings.
- **No separate `design_tokens.json` / `tailwind.config.js`.** Per project principle (smallest thing that works), the frontmatter is the whole token deliverable; machine formats are generated on demand with `npx @google/design.md export`.

---

## Brand derivation (2026-08-21)

- **Palette anchored by sampling the logo, not guessing.** The gold-on-dark hex badges of the original logo were pixel-sampled: the gold averages `#CA9E4C` with a luminous highlight near `#F6CF56` (→ `oklch(72–87% 0.11–0.14 ~85)`); the dark field is a **blue-tinted near-black**, not neutral (`#01081A`, `#00122A`, `#001B38` → `oklch(14–22% ~0.05 255)`); and the hexagon edges carry a restrained **teal-cyan glow** at `#259EBE` (→ `oklch(65% 0.11 221)`). Those three became gold / surface / teal. Sampling first is why the dark surfaces are navy-tinted rather than the default gray-black — it's in the source art.
- **Three keywords → three system roles, deliberately separated.** "Gold" = the accent (rare, one moment per view). "Hexagons" = the geometry (clip-path avatars, chamfered card corners, hex spinner) rather than a color. "Tron/esports" = the dark field + the *single* teal glow signal + sharp small radii. Splitting the keywords across independent axes (color / shape / depth) is what keeps it from collapsing into "neon everything."

## Dark-first (2026-08-21)

- **Dark is the committed product, not a mode.** Esports/Tron and a gold accent both assume a dark field — gold only reads as gold against dark, and the logo is dark. A light theme is documented as a *future full re-derivation* (gold must drop to `primary-strong`/`primary-hairline` for text on white, teal to `secondary-deep`) explicitly to stop someone "adding light mode" by inverting tokens, which would silently fail contrast. One committed theme, done well, over two half-done ones (homelab-scale pragmatism).

---

## Typography (2026-08-21)

- **Chakra Petch for display/structure, not Orbitron.** The obvious "esports/Tron" pick is Orbitron — which is exactly why it's avoided; it's the cliché sci-fi tell and reads as a gamer-logo generator. Chakra Petch has the same squared, technical, HUD character with far more restraint and real legibility at label sizes. Reserved for ALL-CAPS structure (wordmark, titles, overlines, game labels) because a display face carrying body text is the fastest way to make an app look like a poster.
- **Inter for body because of tabular figures.** This app is dense with numbers that must not jitter — durations, capture-times, counts, co-op offsets. Inter has genuine `tnum` tabular figures and is the best-tested dark-UI reading face; it's also shadcn's default, so component chrome lines up for free. Yes, Inter is common — that's the 80% proven half; the Chakra Petch + JetBrains Mono pairing is the 20% that gives the app its face.
- **JetBrains Mono for timecodes.** The co-op feature *is* time-correlation — capture-times and `±0.4s` offsets are load-bearing data, and monospace both reinforces the HUD read and stops digits from shifting between frames. A dedicated mono role earns its place here in a way it wouldn't in a text-only app.
- **Fluid `clamp()` at display sizes only.** A responsive web app spans 375px→1440px+; a fixed hero size that fits mobile looks lost on desktop. `clamp()` handles display/`h1`; everything `h2` and smaller is fixed so line-height rhythm stays predictable. (This is a capability the React-Native example couldn't use — it's the main place the web platform changes the type approach.)
- **Major Third (1.25) ratio.** Enough jump for clear hierarchy without wasting vertical space in a scan-heavy feed; same reasoning as most compact-UI systems.

---

## Color (2026-08-21)

- **OKLCH as the working space; every chroma gamut-checked.** Ramps were generated in OKLCH (perceptually uniform steps) and each step's chroma was **numerically capped to the sRGB gamut ceiling** via bisection — because browsers silently clamp out-of-gamut `oklch()`, so a swatch you eyeball can lie. The cool hues (surface 255, teal 221) have low chroma ceilings near black, which is fine — the surfaces *want* to be quiet.
- **Surfaces are navy-tinted (hue 255), not gray.** Pure gray-black is dead and off-brand; the logo's field is blue-black. Depth is built from **lightness steps** (`surface-void` 11% → `surface-container-highest` 26.5%) rather than shadows, which suits a dark UI where drop-shadows barely show. Chroma tapers at the extremes where tinting is most visible.
- **Text is cool off-white (`#F1F4F6`), never pure `#FFF`.** Pure white on a dark field haloes (halation) and fatigues; L 96.5% with a faint cool tint sits in the world and still hits APCA −100 / 17.9:1.
- **Gold split into text-tiers vs fill-tiers.** On dark, *lighter* gold has *more* contrast, so gold text must come from `primary-bright`/`primary` (APCA −79/−66, both AAA) while the metallic logo-tone `primary-strong` is demoted to borders/large-accents (APCA −54 — headline/large only) and `primary-deep`/`primary-hairline` never carry text. This is the single most important gold rule and the easiest to get wrong ("use the brand gold for everything").
- **Text on gold/semantic fills is near-black `#000411`, never white.** Verified: white on `primary-strong` = 2.2:1 (fail), white on `error` base = 2.6:1 (fail); `#000411` on `primary` = 10.8:1, on `error-bright` = 9.8:1. Dark-on-bright is the only accessible direction for saturated fills, and it also looks more "premium HUD" than white-on-color.
- **Teal is a signal, not a second brand color.** It's fenced to exactly four meanings: co-op/same-moment, focus, live/new, and the scrubber-focus emphasis. Unfenced, a cool accent next to gold drifts into the "neon soup" the brief warned against. The guardrail ("teal without a co-op/focus/live meaning is a bug") is deliberately strict.
- **Semantic ramp uses chroma parity, not equal absolute chroma.** Each status hue sits at ~90% of *its own* ceiling, so success/danger/warning/info read as equally vivid despite very different gamut ceilings (red's ceiling is ~3× cyan's). Equal-C would make some look washed and others radioactive.
- **Warning (hue 62) vs gold (hue 85) is only 23° apart — flagged, not resolved by color.** Rather than distort warning into an ugly hue to separate it from the brand gold, the system keeps warning honest-orange and mandates icon + label on every warning (never color alone). This mirrors the well-trodden error/gold-proximity guardrail and covers the 8% of men with color-vision deficiency. Danger vs warning gets the same icon+text rule.
- **Minimum readable text is `on-surface-muted` (`#8194A9`, 6.4:1).** `on-surface-faint`/`on-surface-disabled` compute to APCA −24/−15 — genuinely unreadable as text, so they're fenced to placeholder/divider/disabled. Naming the floor prevents the slow slide to "light gray on dark looks sleek" illegible metadata.
- **APCA as the primary metric, WCAG alongside.** design-craft's baseline is APCA (better model for dark UI where WCAG 2.x is known to be lenient on light-on-dark); both are reported so a reviewer who wants WCAG numbers has them. All pairings in the spec came from the design-spec `contrast.py` engine on the exact hexes, not hand-maintained.

---

## Layout (spacing folded in) (2026-08-21)

- **4px base, `rem` spacing.** 4px gives the granularity a dense feed needs (4/8/12/16/24/32/48/64) and divides evenly into the 24px vertical rhythm; `rem` (not `px`) so spacing scales if the root font is bumped for accessibility. Matches shadcn/Tailwind's 4px step, so component defaults align with the scale for free.
- **Responsive, desktop-and-mobile — the big departure from the example.** The reference system was mobile-only at 320–428dp; Squadcam is a browsable platform people will open on a laptop. Feed columns scale 1→4 across Tailwind's standard breakpoints, content caps at 1440px centered, and the player column caps at ~960px so video doesn't balloon on wide screens. Tested at 375 / 768 / 1440.
- **44px minimum target, not 48.** Web pointer + touch; 44px is the WCAG 2.5.8 web figure and standard for shadcn/Radix controls. (The example's 48 was a native-mobile guideline.)
- **The video surface is a first-class component.** Playback is the product's core verb (R7/R8/R12), so the player gets its own full component spec — custom chrome over a headless player, gold scrubber (the one place gold is spent freely, because it's the primary interaction), auto-hiding controls, keyboard map, and a co-op affordance. Shipping default browser controls would undercut the whole "platform, not a dropbox" thesis.
- **Co-op rail is the signature surface.** R8's same-moment multi-angle view is the differentiator (VISION), so it gets a dedicated layout (side rail on desktop, horizontal scroll on mobile) with time-offset readouts (`+0.4s`) that make the "same real-world moment" idea legible — the offsets are the feature made visible.
- **Same-moment grouping = a stacked deck card (R9).** Grouped clips collapse to one card with a layered "deck" edge and a teal `CO-OP · N` badge, so the feed shows the moment once instead of N near-duplicate cards — density and the co-op story in one move.
- **No horizontal page scroll; the mobile co-op rail is the one bounded exception.** Same principle as the reference system (off-screen content is content some users never see), relaxed only for the explicitly-scrollable rail.

---

## Elevation & Depth, Shapes, and Components (2026-08-21)

_(The draft's single "Visual Effects" rationale, split to match DESIGN.md's separate Elevation & Depth and Shapes sections.)_

- **Sharp radii (≤6px) + hexagon/chamfer motif instead of soft rounds.** 12–16px pillowy corners are the generic-SaaS tell and fight esports geometry. Geometry is carried by `clip-path`: hexagon-clipped user avatars (the literal logo motif), chamfered top corners on clip cards (HUD framing), and a rotating hex loading spinner. Chamfer is applied to one or two corners, not four, because all-four cuts read as a stop-sign, not a HUD panel.
- **Glow is fenced to four places, explicitly.** Tron invites glowing everything; the anti-slop discipline is to spend glow only where it *signals*: the primary gold CTA on hover, the co-op badge, the newly-ingested edge, and scrubber focus. Everything else gets depth from surface-lightness steps and a navy-black shadow. Ambient glow, aurora blobs, orbs, scanlines, and cyber-grid floors are named-and-banned because they're the exact clichés the brief flagged.
- **One quiet hex-grid texture is the entire decorative budget.** Allowed only on large empty fields (sign-in, share, empty states) at ≤4% opacity, never over content. Naming a single sanctioned decoration is cheaper to enforce than "tasteful decoration."
- **Shadows are navy-black (`rgba(0,4,17,…)`), never neutral or purple-tinted.** A neutral-black shadow on a navy field looks muddy; the tinted shadow disappears into the world correctly.
- **Ingest pipeline is visible as staged status.** The toil-killer's whole point (VISION/PRD R1–R6) is the pipeline, so its stages (Queued → Processing → Ready → Posted, plus Needs-review / Failed) surface as semantic badges on cards and a stepper on detail — the automation is legible, and the precision-gated auto-post (D2) shows its confidence score at "Needs a look."

---

## Motion (2026-08-21)

- **Short durations, named curves, exits ~75% of enters.** Standard craft; a feed that people scan fast shouldn't have slow, showy transitions. The bare `ease` keyword is banned in favor of named curves so motion feels intentional and consistent.
- **Reduced-motion honored, progress indicators exempt.** `prefers-reduced-motion` swaps spatial entrances for crossfades and kills decorative motion-glows, but the hex spinner and the processing pulse stay — they communicate that work is happening, which a stressed "did my clip upload?" user needs.
- **Never animate color alone for status.** Co-op is teal *and* a badge shape; status is color *and* icon *and* text — same color-vision-deficiency guardrail as the palette.

---

## Design Voice (2026-08-21)

- **Clan-native and terse, not corporate and not try-hard "gamer brand."** The audience is ~10 friends who already talk in a squad channel; the app should sound like one of them being genuinely stoked about a clip, with dry humor over exclamation hype. The failure modes at both ends are named: corporate blandness on one side, shoutcaster/emoji cringe on the other.
- **One term per concept, enforced.** "clip" (not video/footage), "co-op"/"angles" (not related/group), "post" = to Slack vs "share link" = public, "the feed" (not timeline/dashboard), "ingest" (system) vs "upload" (user). Ambiguous vocabulary in a small tool makes people learn two words for one thing; picking one each keeps the UI and any future docs consistent.
- **Empty co-op rail shows nothing, not an apology.** A solo clip having no other angles is the *normal* case, so the rail simply hides — a "no related clips" message would nag on the majority of clips. (Contrast with the feed-empty and filter-empty states, which *do* speak, because there the user needs a next action.)
- **Copy gets out of the way of the clips.** The clips and thumbnails are the content and the color; chrome copy stays short so the media leads. This is the voice expression of the ~75% dark-and-quiet color allocation.

---

## Open questions for the user (2026-08-21)

Decisions I made a defensible call on but had to guess — steer these and I'll refine:

- **DQ1 — Exact brand gold.** I derived the gold ramp from the logo's sampled tones (`primary #EBB425`, `primary-bright #FDCB5A` for text). If you have an exact brand gold hex (or prefer the more metallic, slightly desaturated logo tone `#CA9E4C` as the anchor), give it and I'll re-derive the ramp around it.
- **DQ2 — Tron glow intensity.** I kept glow *disciplined* — four sanctioned uses, ≤0.4 alpha, depth mostly from surface steps. Do you want it dialed **up** (more overt neon-HUD, glowing card edges, animated scan accents) or is restrained-and-rare right? This is the single biggest "feel" dial.
- **DQ3 — Light theme: ever?** I committed hard to dark and documented light only as a future re-derivation. Confirm dark-only is fine for the foreseeable future, or tell me light matters (e.g. for the public share view in daylight) and I'll spec it properly rather than as an afterthought.
- **DQ4 — Hexagon-motif intensity.** I used hexagons for avatars, chamfered card corners, badges, and the loading spinner — present but not overwhelming. Want it **heavier** (hex-framed thumbnails, hex feed grid, hex section dividers) or **lighter** (hex only in the logo/avatars, rectangular everywhere else)?
- **DQ5 — Display font.** I chose **Chakra Petch** over the Orbitron cliché for the HUD/esports voice. If you'd rather a specific direction — more aggressive (e.g. Rajdhani condensed), cleaner-geometric (e.g. Michroma/Saira), or you have a brand font — name it and I'll swap the display role.
- **DQ6 — Voice calibration.** I pitched the copy as terse-and-swaggering-teammate. If the clan's actual channel voice is more (or less) profane/meme-heavy, I can push the register — the terminology table and state copy are the easiest thing to tune to your group's real vibe.
