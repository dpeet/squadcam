---
version: alpha
name: Squadcam
description: Dark-first, gold-accented esports design system for the clan's self-hosted game-clip platform — hexagonal motifs, a disciplined Tron edge-glow, and video as a first-class surface.
colors:
  # Gold — the primary accent (rare, one moment per view). Sampled from the logo.
  primary: "#EBB425"            # gold-400 — icons, active states, links, primary CTA fill
  primary-bright: "#FDCB5A"     # gold-300 — luminous gold TEXT, active labels, wordmark, glow highlight
  primary-strong: "#D09D10"     # gold-500 — metallic mid-gold, borders, hex strokes, large accents
  primary-deep: "#AC820B"       # gold-600 — pressed/hover-darken on gold fills
  primary-hairline: "#846306"   # gold-700 — decorative/hairline ONLY, never text
  primary-pale: "#F5EAD4"       # gold-100 — pale gold wash, high-emphasis text on gold surfaces
  # Teal — the single Tron accent (co-op / focus / live). Sampled from the logo edge-glow.
  secondary: "#21AFD3"          # teal-400 — co-op badge, focus ring, teal CTA
  secondary-bright: "#40D0F9"   # teal-300 — bright glow, "live now", focus core
  secondary-strong: "#1B94B4"   # teal-500 — teal borders, co-op connector
  secondary-deep: "#1E748C"     # teal-600 — deep teal, pressed
  # Surfaces — blue-navy near-black (hue 255). The dark field IS the brand.
  surface: "#000A1C"            # page background (default canvas)
  surface-void: "#000411"       # deepest — video letterbox, public-share bg, text-on-gold
  surface-container: "#021229"  # cards, panels, clip cards
  surface-container-high: "#061C37" # raised: hover cards, filter bar, input fills
  surface-container-highest: "#0E2642" # overlay: dropdowns, popovers, toasts, dialogs
  outline: "#1D3450"            # default hairline borders, dividers
  outline-strong: "#354E6F"     # emphasized borders, hover outline, buffered scrubber
  # Text — cool near-white (hue 250). Off-white, never pure #FFF (cuts halation).
  on-surface: "#F1F4F6"         # headings, titles, high-emphasis body
  on-surface-secondary: "#B3BFCC" # body-text workhorse, labels, descriptions
  on-surface-muted: "#8194A9"   # metadata, counts, timestamps (minimum readable)
  on-surface-faint: "#5E6A78"   # placeholder / dividers / decorative — NOT readable text
  on-surface-disabled: "#4A545D" # disabled control labels only
  # Semantic status — chroma-parity ramp. base / bright (text on dark) / surface (badge bg).
  success: "#32BB60"
  success-bright: "#3CD870"
  success-surface: "#1A3520"
  error: "#F76C64"
  error-bright: "#F99A90"
  error-surface: "#4C1C19"
  warning: "#DD872B"
  warning-bright: "#F8A04A"
  warning-surface: "#3D2917"
  info: "#32AED1"
  info-bright: "#3BCAF1"
  info-surface: "#1A323A"
typography:
  # Chakra Petch — display / structural, ALL-CAPS (uppercase applied in CSS).
  display:
    fontFamily: Chakra Petch
    fontSize: 4rem            # prose specifies clamp(2.5rem, 5vw, 4rem); token holds the desktop max
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "0.02em"
  h1:
    fontFamily: Chakra Petch
    fontSize: 2.25rem         # prose: clamp(1.75rem, 3vw, 2.25rem)
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "0.03em"
  h2:
    fontFamily: Chakra Petch
    fontSize: 1.5rem
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "0.02em"
  h3:
    fontFamily: Inter
    fontSize: 1.25rem
    fontWeight: 600
    lineHeight: 1.3
  overline:
    fontFamily: Chakra Petch
    fontSize: 0.75rem
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "0.08em"   # ALL-CAPS structural labels: "CO-OP", "PROCESSING", game chips
  body-lg:
    fontFamily: Inter
    fontSize: 1.125rem
    fontWeight: 400
    lineHeight: 1.6
  body-md:
    fontFamily: Inter
    fontSize: 1rem
    fontWeight: 400
    lineHeight: 1.6
  body-sm:
    fontFamily: Inter
    fontSize: 0.875rem
    fontWeight: 400
    lineHeight: 1.5
  label-md:
    fontFamily: Inter
    fontSize: 0.875rem
    fontWeight: 600           # button / control labels
    lineHeight: 1.2
  caption:
    fontFamily: Inter
    fontSize: 0.75rem
    fontWeight: 400
    lineHeight: 1.4
  mono:
    fontFamily: JetBrains Mono
    fontSize: 0.875rem
    fontWeight: 400
    lineHeight: 1.4
    fontFeature: "'tnum' 1"   # timecodes, durations, capture-time, co-op offsets
  mono-sm:
    fontFamily: JetBrains Mono
    fontSize: 0.75rem
    fontWeight: 400
    lineHeight: 1.4
    fontFeature: "'tnum' 1"   # overlay timecodes on thumbnails
rounded:
  none: 0px                   # full-bleed video letterbox, dividers
  sm: 4px                     # buttons, chips, inputs, badges — the default
  md: 6px                     # cards, player frame, panels, dialogs (never exceed on rectangles)
  full: 9999px                # filter chips, duration pills, count badges
spacing:
  base: 16px
  xxs: 4px                    # icon-to-label gaps, chip inner padding
  xs: 8px                     # within-card line spacing, badge padding
  sm: 12px                    # card padding, control padding, mobile grid gutter
  md: 16px                    # default content gap, card padding
  lg: 24px                    # between blocks, desktop feed gutter, section padding
  xl: 32px                    # between major sections
  xxl: 48px                   # page top/bottom padding, full-width zone gaps
  xxxl: 64px                  # hero spacing, public-share vertical centering
  target: 44px                # minimum interactive target (WCAG 2.5.8)
  content-max: 1440px         # centered content max-width
  player-max: 960px           # video player column cap
components:
  # --- Structural surfaces ---
  app-background:
    backgroundColor: "{colors.surface}"
  letterbox:
    backgroundColor: "{colors.surface-void}"
  clip-card:
    backgroundColor: "{colors.surface-container}"
    textColor: "{colors.on-surface}"
    typography: "{typography.h3}"
    rounded: "{rounded.md}"
    padding: "{spacing.sm}"
  clip-card-hover:
    backgroundColor: "{colors.surface-container-high}"
  popover:
    backgroundColor: "{colors.surface-container-highest}"
    textColor: "{colors.on-surface-secondary}"
    rounded: "{rounded.md}"
    padding: "{spacing.sm}"
  toast:
    backgroundColor: "{colors.surface-container-highest}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
  divider:
    backgroundColor: "{colors.outline}"
    height: 1px
  # --- Buttons ---
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface-void}"
    typography: "{typography.label-md}"
    rounded: "{rounded.sm}"
    height: "{spacing.target}"
    padding: "0 20px"
  button-primary-hover:
    backgroundColor: "{colors.primary-strong}"
  button-primary-active:
    backgroundColor: "{colors.primary-deep}"
    textColor: "{colors.surface-void}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    typography: "{typography.label-md}"
    rounded: "{rounded.sm}"
    height: "{spacing.target}"
  button-ghost:
    textColor: "{colors.on-surface-secondary}"
    typography: "{typography.label-md}"
    rounded: "{rounded.sm}"
  button-coop:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.surface-void}"
    typography: "{typography.label-md}"
    rounded: "{rounded.sm}"
    height: "{spacing.target}"
  button-coop-hover:
    backgroundColor: "{colors.secondary-strong}"
  button-destructive:
    textColor: "{colors.error-bright}"
    typography: "{typography.label-md}"
    rounded: "{rounded.sm}"
    height: "{spacing.target}"
  button-destructive-hover:
    backgroundColor: "{colors.error-surface}"
  icon-button:
    textColor: "{colors.on-surface-secondary}"
    rounded: "{rounded.sm}"
    size: "{spacing.target}"
  # --- Links ---
  link:
    textColor: "{colors.primary-bright}"
  link-hover:
    textColor: "{colors.primary}"
  # --- Filters ---
  filter-chip:
    backgroundColor: "{colors.surface-container-high}"
    textColor: "{colors.on-surface-secondary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.full}"
    padding: "0 12px"
  filter-chip-active:
    backgroundColor: "{colors.surface-container-high}"
    textColor: "{colors.primary-bright}"
    rounded: "{rounded.full}"
  # --- Video / co-op ---
  duration-pill:
    backgroundColor: "{colors.surface-void}"
    textColor: "{colors.on-surface}"
    typography: "{typography.mono-sm}"
    rounded: "{rounded.full}"
    padding: "2px 6px"
  scrubber-track:
    backgroundColor: "{colors.outline}"
    height: 4px
  scrubber-buffered:
    backgroundColor: "{colors.outline-strong}"
    height: 4px
  scrubber-progress:
    backgroundColor: "{colors.primary}"
    height: 4px
  coop-badge:
    backgroundColor: "{colors.surface-void}"
    textColor: "{colors.secondary-bright}"
    typography: "{typography.overline}"
    rounded: "{rounded.full}"
    padding: "2px 8px"
  coop-connector:
    backgroundColor: "{colors.secondary-deep}"
    height: 1px
  badge-hairline:
    backgroundColor: "{colors.primary-hairline}"
    height: 1px
  # --- Inputs ---
  input-field:
    backgroundColor: "{colors.surface-container-high}"
    textColor: "{colors.on-surface}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    height: "{spacing.target}"
    padding: "0 12px"
  input-placeholder:
    textColor: "{colors.on-surface-faint}"
  label-disabled:
    textColor: "{colors.on-surface-disabled}"
  label-gold-pale:
    textColor: "{colors.primary-pale}"
  # --- Ingest / status badges (backgroundColor/textColor pairs all >= 4.5:1) ---
  status-queued:
    backgroundColor: "{colors.surface-container-high}"
    textColor: "{colors.on-surface-muted}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  status-processing:
    backgroundColor: "{colors.info-surface}"
    textColor: "{colors.info-bright}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  status-ready:
    backgroundColor: "{colors.success-surface}"
    textColor: "{colors.success-bright}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  status-posted:
    backgroundColor: "{colors.surface-container}"
    textColor: "{colors.primary}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  status-review:
    backgroundColor: "{colors.warning-surface}"
    textColor: "{colors.warning-bright}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  status-failed:
    backgroundColor: "{colors.error-surface}"
    textColor: "{colors.error-bright}"
    typography: "{typography.overline}"
    rounded: "{rounded.sm}"
  dot-success:
    backgroundColor: "{colors.success}"
    size: 8px
  dot-error:
    backgroundColor: "{colors.error}"
    size: 8px
  dot-warning:
    backgroundColor: "{colors.warning}"
    size: 8px
  dot-info:
    backgroundColor: "{colors.info}"
    size: 8px
---

# DESIGN.md — Squadcam

Design language for the Squadcam web app — the clan's self-hosted game-clip platform. The YAML tokens above are **normative**; agents building UI use only those values. The prose below is context — brand rationale and how to apply each token. Descriptive names in the prose ("gold", "teal", "the navy field") map to the systematic token names in the frontmatter.

**Tech stack:** Vite + React + shadcn/ui + SCSS. Tokens map to CSS custom properties (`--sc-*`) consumed by SCSS and by shadcn/Radix via their `hsl(var(--…))` slots. Machine formats (Tailwind theme, DTCG `tokens.json`) are generated on demand from this file with `npx @google/design.md export` — do not hand-maintain a second token artifact.
**Brand source of truth:** the hex mark `LogoMark` in `frontend/src/icons.tsx` and the YAML tokens at the top of DESIGN.md. Gold, the navy-black field, and the teal edge-glow were pixel-sampled from the original logo.
**Method:** OKLCH is the source of truth for deriving each ramp; hex is the implementation value in the tokens. Contrast verified programmatically (APCA Lc + WCAG 2.x) — see § Colors.

---

## Overview

Squadcam is the shared home for a ~10-person gaming clan's best clips — a browsable feed, watch-in-browser playback, and a signature **co-op view** that stitches together multiple players' clips of the same real-world moment. It replaces the manual record→sync→ffmpeg→post-to-Slack toil with an automated pipeline, and grows into the clan's clip platform.

**Personality:** confident, clan-native esports — a little swaggering, never corporate and never try-hard "gamer brand." The feel is an **esports/Tron HUD**: deep dark fields, sharp geometric edges, a rich **gold** accent, hexagonal motifs, and a single disciplined luminous **teal** glow. It should read as a piece of gear the squad is proud of, not a SaaS dashboard.

**Audience:** the clan itself — people who already talk in a squad channel and scan fast. Two power sharers today (Devon on Pacific, Sam on Eastern), the rest watching and starting to contribute.

**Emotional target:** the clips are the content and supply most of the color on screen; the chrome stays dark, quiet, and precise so a great play pops. Dense enough to browse a lot of clips, sharp enough to feel like esports, restrained enough that the one gold CTA and the one teal co-op signal always mean something. Anti-goal: neon soup — glowing everything, pure cyan, drop-shadow abuse.

**Dark-first and dark-committed.** Esports/Tron and a gold accent both assume a dark field; the dark palette below is the product. A light variant is a future full re-derivation (§ Colors), not a token inversion — do not attempt light by flipping these values.

---

## Colors

Dark-first. OKLCH is the source of truth (used to derive every ramp); **hex is the implementation value** in the tokens. Anchors sampled from the logo: gold `oklch(72% 0.11 85)`, dark field `oklch(14–22% ~0.05 255)`, teal edge-glow `oklch(65% 0.11 221)`. Every ramp step's chroma is capped to stay in sRGB gamut (browsers silently clamp out-of-gamut `oklch()`, so these were verified numerically, not eyeballed).

### Surfaces — the navy near-black field (hue 255)

The dark field *is* the brand — tinted toward navy, never pure gray-black. Depth comes from these lightness steps, not from shadows.

| Token | OKLCH | Hex | Use |
|-------|-------|-----|-----|
| `surface-void` | oklch(11.0% 0.036 255) | `#000411` | Deepest — video letterbox, public-share bg, page gutters, **text on gold/semantic fills** |
| `surface` | oklch(14.5% 0.045 255) | `#000A1C` | **Page background** (default canvas) |
| `surface-container` | oklch(18.5% 0.053 255) | `#021229` | **Cards, panels, clip cards** |
| `surface-container-high` | oklch(22.5% 0.060 255) | `#061C37` | Raised: hover cards, filter bar, input fills |
| `surface-container-highest` | oklch(26.5% 0.062 255) | `#0E2642` | Overlay: dropdowns, popovers, toasts, dialogs |
| `outline` | oklch(32.0% 0.058 255) | `#1D3450` | Default hairline borders, dividers |
| `outline-strong` | oklch(42.0% 0.062 255) | `#354E6F` | Emphasized borders, hover outline, buffered scrubber |

### Text — cool near-white (hue 250)

| Token | OKLCH | Hex | Use | On `surface` |
|-------|-------|-----|-----|--------------|
| `on-surface` | oklch(96.5% 0.004 250) | `#F1F4F6` | Headings, clip titles, high-emphasis body. Off-white, not pure `#FFF`, to cut halation. | APCA −100 / 17.9:1 |
| `on-surface-secondary` | oklch(80.0% 0.023 250) | `#B3BFCC` | **Body-text workhorse**, labels, descriptions | APCA −67 / 10.6:1 |
| `on-surface-muted` | oklch(66.0% 0.037 250) | `#8194A9` | Metadata, counts, timestamps. **Minimum readable text.** | APCA −43 / 6.4:1 |
| `on-surface-faint` | oklch(52.0% 0.027 250) | `#5E6A78` | Placeholder, dividers, decorative — **not readable text** | APCA −24 / 3.6:1 |
| `on-surface-disabled` | oklch(44.0% 0.020 250) | `#4A545D` | Disabled control labels only | 2.6:1 |

### Gold — the primary accent (hue 85)

The signature. Disciplined — accent, not wallpaper (§ Do's and Don'ts). Lighter tiers read as text on dark; deeper tiers are fills and borders.

| Token | OKLCH | Hex | Use | On `surface` |
|-------|-------|-----|-----|--------------|
| `primary-pale` | oklch(94.0% 0.032 85) | `#F5EAD4` | Pale gold wash — rare, high-emphasis text on gold-filled surfaces | APCA −95 |
| `primary-bright` | oklch(86.5% 0.141 85) | `#FDCB5A` | **Luminous gold** — gold *text*, active labels, wordmark, glow highlight | APCA −79 / 13.1:1 |
| `primary` | oklch(80.0% 0.156 85) | `#EBB425` | **Primary gold** — icons, active states, links, primary CTA fill | APCA −66 / 10.5:1 |
| `primary-strong` | oklch(72.5% 0.146 85) | `#D09D10` | Metallic mid-gold (logo tone) — borders, hex strokes, large accents | APCA −54 / 8.0:1 |
| `primary-deep` | oklch(63.0% 0.127 85) | `#AC820B` | Pressed / hover-darken on gold fills | APCA −39 |
| `primary-hairline` | oklch(52.0% 0.105 85) | `#846306` | Darkest gold — decorative/hairline only. **Fails as text** (APCA −24). | — |

**Text ON gold fills:** always `surface-void` `#000411` (near-black). `#000411` on `primary` = APCA +68 / 10.8:1; on `primary-strong` = +56 / 8.3:1. **Never white on gold** (`on-surface` on `primary-strong` = 2.2:1, FAIL).

### Teal — the single Tron accent (hue 221)

Sampled from the logo's edge-glow. **Reserved and rare:** the co-op / same-moment signal, focus rings, "live"/"new" indicators, and the one earned glow. It is the *only* cool accent and must not become a second brand color.

| Token | OKLCH | Hex | Use | On `surface` |
|-------|-------|-----|-----|--------------|
| `secondary-bright` | oklch(80.0% 0.131 221) | `#40D0F9` | Bright glow highlight, focus-ring core, "live now" | APCA −69 / 10.9:1 |
| `secondary` | oklch(70.0% 0.122 221) | `#21AFD3` | **Primary teal** — co-op badge, focus ring, teal CTA | APCA −52 / 7.7:1 |
| `secondary-strong` | oklch(62.0% 0.108 221) | `#1B94B4` | Teal borders, co-op connector lines | APCA −39 |
| `secondary-deep` | oklch(52.0% 0.086 221) | `#1E748C` | Deep teal, pressed | — |

Text on `secondary` fill: `surface-void` `#000411` = APCA +54 / 7.9:1.

### Semantic status

Chroma-parity ramp (each hue at ~90% of its own gamut ceiling, so all read equally vivid). Used for pipeline/ingest status and errors. `-surface` is a dark tinted badge background; `-bright` is the text/icon color on dark.

| Role | Base | Bright (text on dark) | Surface (badge bg) | `-bright` on `-surface` |
|------|------|-----------------------|--------------------|-------------------------|
| **Success** (posted, ready) | `#32BB60` | `#3CD870` | `#1A3520` | 7.1:1 |
| **Error** (failed) | `#F76C64` | `#F99A90` | `#4C1C19` | 6.8:1 |
| **Warning** (needs review) | `#DD872B` | `#F8A04A` | `#3D2917` | 6.6:1 |
| **Info** (processing) | `#32AED1` | `#3BCAF1` | `#1A323A` | 7.0:1 |

**Text on solid semantic base fills** is `surface-void` `#000411`, never white — white on `error` base = 2.6:1 (FAIL). Dark-on-bright reads well: `#000411` on `error-bright` = +63 / 9.8:1.

### Color Allocation

- **~75% — dark surfaces + text:** `surface`/`surface-container`/`-high` fields with `on-surface` / `-secondary` / `-muted`. Clip thumbnails supply most of the on-screen color; the chrome stays dark.
- **~15% — gold accent:** one gold moment per view — the primary CTA, or active nav, or the wordmark. If two golds compete, demote one.
- **~10% — teal + status:** teal only for co-op/focus/live; semantic colors only for status and errors. Signals, not decoration.

### Accessible Pairings (verified — APCA Lc / WCAG 2.x)

APCA thresholds: **Lc 75** body / **60** labels / **45** headlines / **15** non-text. Computed with the design-spec `contrast.py` engine on the exact hexes; every component `backgroundColor`/`textColor` pair in the frontmatter is ≥ 4.5:1.

**Excellent (body-safe, APCA ≥ 60 / WCAG ≥ 7):** `on-surface` on any surface (−99…−100 / 15.5–18.5:1); `on-surface-secondary` on any surface (−65…−67 / 9.1–11:1); `primary-bright` on dark (−79 / 13.1:1); `primary` on dark (−66 / 10.5:1); `secondary`/`secondary-bright` on dark (−52/−69 / 6.6–11:1); `surface-void` on `primary` fill (+68 / 10.8:1).

**Good (labels/metadata, APCA ≥ 43 / WCAG ≥ 4.5):** `on-surface-muted` on dark (−42…−44 / 5.5–6.6:1); `primary-strong` on dark (−52…−54 / 6.9–8.3:1, headline/large or non-text); semantic `-bright` on `-surface` (−57…−65 / 6.6–9.7:1).

**Failing pairings — do NOT use (replacement given):**
- **White / `on-surface` on gold** (`primary`/`primary-strong`) — 2.2:1 → use `surface-void` on gold (10.8:1)
- **White on any semantic base fill** — 2.6–4:1 → use `surface-void` on the fill, or the `-bright` shade as text on `-surface`
- **`primary-hairline` `#846306` as text** — APCA −24 / 3.6:1 → use `primary-bright`/`primary`; hairline is decorative only
- **`on-surface-faint` `#5E6A78` as readable text** — APCA −24 / 3.6:1 → use `on-surface-muted` minimum
- **`on-surface-disabled` as active text** — 2.6:1 → disabled state only

### Light Variant (future, not v1)

Dark is the committed product. A light theme would be a full re-derivation: page `#F4F6FA`, gold shifts to `primary-strong`/`primary-hairline` for text contrast (gold above `primary-strong` fails on white), teal to `secondary-deep`. Do **not** invert these tokens — the accents will fail contrast. Log it as a decision when built.

---

## Typography

### Font Families

- **Display / structural — Chakra Petch.** A squared, technical HUD sans; carries the esports/Tron personality. Used ALL-CAPS for the `SQUADCAM` wordmark, page titles, section dividers, game labels, overlines. Not for running text. `font-family: 'Chakra Petch', system-ui, sans-serif;` (tokens: `display`, `h1`, `h2`, `overline`).
- **Body / UI — Inter.** The reading and interface workhorse — dense, legible on dark, with real **tabular figures** (`tnum`) for the timestamps, durations, and counts that fill this app. `font-family: 'Inter', system-ui, sans-serif;` (tokens: `h3`, `body-lg`, `body-md`, `body-sm`, `label-md`, `caption`).
- **Mono / timecode — JetBrains Mono.** Capture-times, clip durations, scrubber readouts, and the co-op correlation offsets. Monospace reinforces the HUD read and keeps digits from shifting. `font-family: 'JetBrains Mono', ui-monospace, monospace;` (tokens: `mono`, `mono-sm`).

Self-hosted app — bundle all three as `woff2` via `@font-face`; don't hotlink. Load Chakra Petch 500/600/700, Inter 400/500/600/700, JetBrains Mono 400/500.

### Type Scale (Major Third — 1.25, fluid at the top)

Base is **16px = 1rem**. Display sizes use `clamp()` so they scale between mobile and desktop (the tokens hold the desktop max — the CSS applies the clamp); everything at `h3` and below is fixed.

| Token | Size (CSS) | Line Height | Font | Use |
|-------|-----------|-------------|------|-----|
| `display` | `clamp(2.5rem, 5vw, 4rem)` | 1.05 | Chakra Petch 700, CAPS | Wordmark, public-share hero, empty-state hero |
| `h1` | `clamp(1.75rem, 3vw, 2.25rem)` | 1.15 | Chakra Petch 600, CAPS | Page titles ("THE FEED", "CLIP") |
| `h2` | `1.5rem` | 1.2 | Chakra Petch 600 | Feed section / group headers |
| `h3` | `1.25rem` | 1.3 | Inter 600 | Card titles, clip titles, dialog titles |
| `overline` | `0.75rem` | 1.2 | Chakra Petch 600, CAPS, `0.08em` | Structural labels: "CO-OP", "PROCESSING", game chips, rail headers |
| `body-lg` | `1.125rem` | 1.6 | Inter 400 | Lead paragraphs, public-share caption |
| `body-md` | `1rem` | 1.6 | Inter 400 | Default body, descriptions |
| `body-sm` | `0.875rem` | 1.5 | Inter 400/500 | Secondary UI, card meta, filter labels |
| `label-md` | `0.875rem` | 1.2 | Inter 600 | Button and control labels |
| `caption` | `0.75rem` | 1.4 | Inter 400 | Captions, counts, muted metadata |
| `mono` | `0.875rem` | 1.4 | JetBrains Mono 400 | Timecodes, durations, capture-time, technical readouts |
| `mono-sm` | `0.75rem` | 1.4 | JetBrains Mono 400 | Overlay timecodes on thumbnails, dense metadata |

### Weight & Rhythm

- Chakra Petch: 700 wordmark/hero, 600 titles/overlines. Inter: 600 titles/labels/active, 500 emphasis, 400 body, 700 rare numeric punch. Mono: 400.
- **Vertical rhythm base: 24px** (`body-md` 16px × 1.6). Vertical spacing is multiples of the 4px grid (§ Layout), which divides evenly into 24.

### Rules

- **Chakra Petch is ALL-CAPS structure only** — wordmark, titles, overlines, game labels. Never sentences; always `text-transform: uppercase` + `letter-spacing 0.04–0.08em` (caps need tracking). Never italic.
- **Inter is sentence case**, never ALL-CAPS (that's Chakra Petch's job). **JetBrains Mono** for numeric/timecode readouts.
- **Numbers that align or update use tabular figures** (`tnum`) or JetBrains Mono — durations, counts, timecodes must not jitter.
- **No italics anywhere** — emphasis is weight or color. Minimum readable body size 14px (`body-sm`); 12px (`caption`) is for genuinely secondary metadata. Cap body measure ~68ch.

---

## Layout

Responsive web app — desktop **and** mobile (this is a browsable platform, not a mobile-only app). Spacing lives here too (spacing tokens in the frontmatter).

### Spacing System

CSS `px`/`rem`; base font 16px so `1rem = 16px`. Spacing tokens are `rem`-scaled (scale with root font); target/sizing tokens are `px`.

| Token | px | Use |
|-------|-----|-----|
| `xxs` | 4 | Icon-to-label gaps, chip inner padding, tight optical adjustments |
| `xs` | 8 | Within-card line spacing, badge padding, dense list gaps |
| `sm` | 12 | Card content padding, control padding, mobile grid gutter |
| `md` | 16 | Default content gap, card padding, standard spacing |
| `lg` | 24 | Between content blocks, desktop feed gutter, section padding |
| `xl` | 32 | Between major sections, above section headers |
| `xxl` | 48 | Page top/bottom padding, between full-width zones |
| `xxxl` | 64 | Hero spacing, public-share vertical centering |

**4px base unit** — all spacing is a multiple of 4 (divides evenly into the 24px rhythm; matches shadcn/Tailwind's step). Choose from the scale only; use `gap` for sibling spacing; between two adjacent values pick the smaller.

### Density & Targets

- **Feed:** medium density — cards are the content. `lg` (24) grid gutter desktop, `sm` (12) mobile. Within a card: `xs` (8) between meta lines, `sm` (12) body padding. Detail page: `lg`–`xl` between player, metadata, and co-op rail.
- **Minimum interactive target: 44×44px** (`target`; WCAG 2.5.8). Icon buttons render a 20–24px glyph inside a 44px hit area. Minimum `xs` (8) between adjacent targets.

### Breakpoints (Tailwind/shadcn defaults)

| Token | min-width | Feed columns | Notes |
|-------|-----------|--------------|-------|
| (base) | 0 | 1 | Phone. 16px page padding. Player full-bleed width. |
| `sm` | 640px | 1–2 | Large phone / small tablet |
| `md` | 768px | 2 | Tablet. Filters collapse to a sheet. |
| `lg` | 1024px | 3 | Laptop. Detail: player + co-op rail side by side. |
| `xl` | 1280px | 3–4 | Desktop. Content max-width engages. |
| `2xl` | 1536px | 4 | Wide. Content capped, centered. |

**Content max-width 1440px** (`content-max`), centered, `xxl` (48) side gutters at `xl`+. The player detail column caps at **960px** (`player-max`) so playback stays comfortable; the co-op rail takes the remainder.

### Page Structure

```
┌──────────────────────────────────────────────┐
│  Top bar (sticky, 64px)                       │  wordmark · nav · filters · user
├──────────────────────────────────────────────┤
│  Content (max-width 1440, centered)           │
│  ┌─────────┬─────────┬─────────┬─────────┐    │
│  │ clip    │ clip    │ clip    │ clip    │    │  feed grid
│  │ card    │ card    │ card    │ card    │    │
│  └─────────┴─────────┴─────────┴─────────┘    │
└──────────────────────────────────────────────┘
```

- **Top bar:** 64px, sticky, `surface-container` with an `outline` bottom hairline (a downward shadow when scrolled). Left: `SQUADCAM` wordmark (Chakra Petch, gold hex mark). Nav (Feed). Right: filter entry, user hex avatar. No bottom tab bar — this is web.
- **Filters:** a horizontal chip row under the top bar on desktop; a slide-in `Sheet` on mobile.

### Feed Grid

- CSS Grid, `repeat(auto-fill, minmax(280px, 1fr))` capped by the column counts above; gutter `lg` (24) desktop / `sm` (12) mobile.
- Clip card: 16:9 thumbnail + metadata footer (title, user, game, time, duration), min-width 280px.
- **Same-moment groups (R9):** a group renders as one **stacked card** — the primary thumbnail with a slight offset "deck" edge behind it (2 layered `surface-container-high` slivers) and a teal `CO-OP · N` overline badge top-left. Clicking opens the group, not a single clip.

### Clip Detail (R8)

```
lg+:  ┌────────────────────────┬───────────────┐
      │  Video player (16:9)   │  CO-OP RAIL    │
      │  max 960px             │  same-moment   │
      ├────────────────────────┤  clips, other  │
      │  Title · user · game   │  angles        │
      │  time · actions        │  (vertical)    │
      │  description           │                │
      └────────────────────────┴───────────────┘
base–md: player, then metadata, then co-op rail stacks below (horizontal scroll rail).
```

### Public Share (R12)

Minimal, chrome-free, outside-tailnet. `surface-void` background, centered single player (max 960px), a small `SQUADCAM` wordmark + clip title + user/game/date, a quiet "Shared from Squadcam" footer. No nav/feed/filters. Pre-transcoded small file only (50 Mbps up ceiling — § Do's and Don'ts).

### Sign-in (R11)

Single centered card (max 400px) on `surface-void`, hex-motif `SQUADCAM` badge above, one primary button — **"Sign in with Tailscale"** (gold CTA). No username/password fields (OIDC only). One line of muted helper text.

### Z-Index Scale

| Layer | z-index | Use |
|-------|---------|-----|
| `z-base` | 0 | Default content |
| `z-card` | 10 | Cards, group-stack offset layers |
| `z-video-controls` | 20 | Player control bar over video |
| `z-sticky` | 30 | Sticky top bar, sticky filter row |
| `z-dropdown` | 40 | Popovers, dropdowns, filter menus |
| `z-sheet` | 50 | Mobile filter sheet |
| `z-overlay` | 60 | Dialogs, modals, lightbox |
| `z-toast` | 70 | Toasts, ingest notifications |

### Layout Rules

- Content flows vertically within the centered max-width container. **No horizontal page scroll** — the mobile co-op rail is the one bounded, explicitly-scrollable exception.
- Top bar stays visible (sticky), never collapses on scroll. Use flex/grid + `gap`; reserve absolute positioning for player chrome, overlays, and the group-stack offset. Test the feed at 375 / 768 / 1440px.

---

## Elevation & Depth

Depth is built from **surface-lightness steps, not shadows** — drop-shadows barely register on a dark field. The stack climbs `surface-void` → `surface` → `surface-container` → `surface-container-high` → `surface-container-highest`, each a measured OKLCH lightness step (11% → 26.5%). A raised element is a lighter navy, not a shadowed one.

- **Borders define edges:** `outline` for default hairlines/dividers, `outline-strong` for emphasized or hover outlines. A 1px `outline` frame separates a card from its field more reliably than a shadow here.
- **Shadows are used sparingly**, tinted navy-black (`rgba(0,4,17,…)`), never neutral black and never purple:
  - `shadow-card` — `0 4px 16px rgba(0,4,17,0.5)` — clip card on hover, dropdowns
  - `shadow-overlay` — `0 8px 32px rgba(0,4,17,0.6)` — dialogs, popovers, sheets
- **Glow is a signal, spent deliberately** — the "earned" depth of the Tron look, allowed in exactly four places:
  - `glow-gold` — `0 0 16px rgba(235,180,37,0.35)` — primary gold CTA on hover, active wordmark
  - `glow-teal` — `0 0 16px rgba(33,175,211,0.40)` — co-op / same-moment badge, "newly-ingested / live" edge, video-scrubber focus
  - **Nowhere else.** No glow on body text, cards at rest, icons, or headings. Never stack a shadow and a glow on one element. Ambient page glow, aurora blobs, and floating orbs are banned (§ Do's and Don'ts).

---

## Shapes

Esports/Tron = crisp edges. Radii are **small**; the hexagon/chamfer motif carries the geometry, not pillowy rounds.

### Radius Scale (`rounded` tokens)

| Token | px | Use |
|-------|----|----|
| `none` | 0 | Full-bleed video letterbox, dividers |
| `sm` | 4 | Buttons, chips, inputs, badges — the default |
| `md` | 6 | Cards, player frame, panels, dialogs |
| `full` | 9999 | Filter chips, duration pills, count badges |

**Never exceed 6px radius on a rectangular surface** — soft 12–16px rounds read as generic SaaS and fight the geometry.

### Hexagon & Chamfer Motif (`clip-path`, not radius tokens)

The literal brand motif, applied through CSS `clip-path` (these are geometry, not `rounded` values):

- **Hex avatars** — user avatars are hexagon-clipped (`clip-path` regular hexagon) with a 1px `primary-strong` stroke. Sizes 24 (card meta), 32 (rail), 40 (top bar), 64 (profile).
- **Chamfered cards** — clip cards cut the **top two corners** at ~10px 45° (`clip-path`) for a HUD-panel read. Chamfer one or two corners, never all four (all-four reads as a stop-sign).
- **Hex loading mark** — the loading spinner is a rotating hexagon outline (§ Motion).
- **Hex badges** — game/count badges use the hex or pill shape with a `primary-strong` or `primary-hairline` 1px stroke.
- Monoline icons (one library, `currentColor`, stroke matched to adjacent text weight); iconography is line-based to match border weights.

### Imagery & Texture

- **Thumbnails and video are the imagery.** The UI supplies no decorative photography or illustration. Never over-darken or crop a thumbnail so the play moment can't be read.
- **One sanctioned decoration:** a very low-contrast hexagon-grid texture (`outline` on `surface-void`, ≤4% opacity) on large empty fields only — sign-in, public share, empty states. Background texture, never over content. That is the entire decorative budget — no gradient meshes, bokeh, scanlines, or perspective "cyber-grid" floors.

---

## Components

Full token maps are in the frontmatter (`components:`); every `backgroundColor`/`textColor` pair is ≥ 4.5:1. This section is application guidance. Component sub-tokens hold only spec properties (`backgroundColor`, `textColor`, `typography`, `rounded`, `padding`, `size`, `height`, `width`) — borders, glow, and states that have no token property are described here in prose.

### Buttons

- **`button-primary`** — gold fill (`primary`), `surface-void` text, `label-md`, `rounded.sm`, 44px tall. The highest-emphasis CTA and **rare** — one per view ("Post to Slack", "Sign in with Tailscale", "Share"). Hover: fill darkens to `primary-strong` (`button-primary-hover`) + `glow-gold`. Pressed: `primary-deep` (`button-primary-active`). Disabled: `surface-container-high` fill, `label-disabled` text, no glow.
- **`button-secondary`** — outline style: transparent-reading fill on `surface` with an `outline-strong` 1px border (border in prose) and `on-surface` label. "Copy link", "Cancel".
- **`button-ghost`** — text-only (`on-surface-secondary`), no fill; hover lifts label to `primary-bright`. Low-emphasis inline actions.
- **`button-coop`** — teal fill (`secondary`), `surface-void` text. Co-op-context primary ("View all angles"). Hover: `secondary-strong`.
- **`button-destructive`** — text-only: no fill, `error-bright` label, `label-md`, `rounded.sm`, 44px. Quiet at rest so it never competes with the Post CTA. Hover fills `error-surface` (`button-destructive-hover`); the confirm in its delete popover wears that fill at rest, focus on Cancel.
- **`icon-button`** — 44px hit area, 20–24px glyph, `on-surface-secondary`, `rounded.sm`. Player controls, top-bar actions, close.
- Focus-visible on every button: `secondary` 2px ring, 2px offset.

### Clip Card (the core unit)

`clip-card`: `surface-container` fill, `on-surface` title (`h3`), `rounded.md`, top-two corners chamfered (§ Shapes), 1px `outline` border. Hover (`clip-card-hover`): `surface-container-high` fill + `outline-strong` border + `translateY(-2px)` + `shadow-card`.
- **Thumbnail** 16:9, `object-fit: cover`, `surface-void` letterbox. Overlays: `duration-pill` bottom-right (mono-sm on `surface-void`), centered play glyph on hover, game overline chip top-left.
- **Footer** (`sm` padding): title (1 line, ellipsis) → user + game row (`body-sm`, `on-surface-muted`, hex avatar) → capture-time (`mono-sm`, `on-surface-muted`).
- **Co-op variant:** stacked deck edge + `coop-badge` (`CO-OP · N`) top-left; opens the group. **Newly-ingested variant:** a thin `secondary-bright` top edge-glow for the session it's new, then decays.

### Video Player (first-class — R7/R8/R12)

The video surface is a primary component, not an afterthought.
- **Frame** 16:9, `letterbox` (`surface-void`), `rounded.md`. Poster = thumbnail until play.
- **Control bar** auto-hides after 2.5s idle, returns on pointer move / focus; `surface-void` at ~85% gradient from the bottom. Left→right: play/pause, `mono` current-time / duration, the **gold scrubber**, volume, settings (quality/speed), fullscreen. Icon buttons 44px.
- **Scrubber** — the one place gold is used liberally (it's the primary interaction): `scrubber-track` (`outline`), `scrubber-buffered` (`outline-strong`), `scrubber-progress` (`primary`), thumb a small gold hex; hover shows a `mono-sm` timecode tooltip; focus gets `glow-teal`.
- **Keyboard:** space play/pause, ←/→ ±5s, ↑/↓ volume, `f` fullscreen, `m` mute; brief on-screen hint on first focus.
- **Loading:** centered gold hex spinner over the poster, never a bare spinner. **Co-op affordance:** a `secondary` "N angles" chip top-right links to the rail.
- Use a headless player (native `<video>` + custom chrome, or `vidstack`/`media-chrome`) styled with these tokens — never default browser controls.

### Co-op Rail (R8)

Vertical list (desktop right column) / horizontal scroll rail (mobile, below player) of same-moment clips. Header: `overline` "CO-OP · SAME MOMENT" with a `secondary` accent underline. Each item: small 16:9 thumb + user (hex avatar) + relative capture-offset (`mono-sm`, e.g. `+0.4s`) showing how the angles align in time. The active clip has a `primary` left edge. A faint `coop-connector` (`secondary-deep`) ties rail items to the main player (the one earned Tron line).

### Filter Chips (R7)

`filter-chip`: `rounded.full`, `surface-container-high` fill, `on-surface-secondary`, 1px `outline` border. Active (`filter-chip-active`): `primary` border + `primary-bright` text + same fill (not a full gold fill — keeps gold rare). Groups: **Game**, **User**, **Date** (Date via popover calendar). "Clear filters" is a ghost button when any filter is active. Row on desktop; `Sheet` on mobile with an "N active" count on the trigger.

### Ingest / Upload Status (R1–R6)

The pipeline is visible. Status badges (all `overline`, all pairs ≥ 4.5:1):

| Stage | Component | Colors |
|-------|-----------|--------|
| Queued | `status-queued` | `surface-container-high` / `on-surface-muted` + `dot-` |
| Processing | `status-processing` | `info-surface` / `info-bright`, animated pulse |
| Ready | `status-ready` | `success-surface` / `success-bright` |
| Posted | `status-posted` | `surface-container` / `primary` (outline gold) |
| Needs review | `status-review` | `warning-surface` / `warning-bright` + `mono` confidence score |
| Failed | `status-failed` | `error-surface` / `error-bright` |

Status appears as a badge on the card (top-right) until Ready, and as a stage stepper on detail/admin. Auto-post confidence (D2) shows as a small `mono` score by "Needs a look". Status dots (`dot-success`/`-error`/`-warning`/`-info`) pair color with the badge shape and label — never color alone. Toasts (`toast`) for transitions, `z-toast`, auto-dismiss 5s.

### Inputs, Popovers, Avatars

`input-field`: `surface-container-high` fill, `on-surface` text, `rounded.sm`, 44px, `on-surface-faint` placeholder (`input-placeholder`). `popover`/`toast`: `surface-container-highest`. Hex avatars per § Shapes; game badges are `overline` chips with a `primary-strong` or `primary-hairline` hairline.

### States (every component)

Hover (border/elevation lift, never a jarring color swap) · focus-visible (`secondary` 2px ring, 2px offset, keyboard only) · active (darken one step) · disabled (`surface-container-high` fill, `label-disabled`, no glow, `not-allowed`) · loading (`surface-container-high` skeleton shimmer for cards; gold hex spinner for the player) · empty/error (see § Design Voice — always a next action).

---

## Do's and Don'ts

### Color

- **Do keep gold rare — one gold moment per view.** Primary CTA *or* active nav *or* the wordmark leads; don't light all three at once. Gold everywhere cheapens it.
- **Do use `surface-void` `#000411` for text on gold and on semantic fills.** **Don't** put white on gold or on a semantic base fill — both fail contrast.
- **Do draw gold text from `primary-bright`/`primary`.** **Don't** carry text on `primary-strong` (headline/large only), `primary-deep`, or `primary-hairline`.
- **Do treat `on-surface-muted` `#8194A9` (6.4:1) as the minimum readable text.** **Don't** use `on-surface-faint`/`-disabled` for anything read — placeholder/decorative/disabled only.
- **Do keep teal to the co-op / focus / live signal.** **Don't** let it become a second general-purpose accent — teal without a same-moment, focus, or live meaning is a bug.
- **Don't rely on color alone for status.** `warning` (hue 62) and gold (hue 85) are only 23° apart — every warning carries its flag icon + label; danger vs warning too (8% of men have color-vision deficiency).

### Typography

- **Do reserve Chakra Petch for ALL-CAPS structure**, always tracked (`0.04–0.08em`). **Don't** set it as body or a sentence, and never italic.
- **Do keep Inter sentence-case; use JetBrains Mono for timecodes/counts.** **Don't** ALL-CAPS Inter or animate numbers without tabular figures.
- **Don't use italics anywhere** — emphasis is weight or color.

### Space & Shape

- **Do choose spacing from the 4px scale** and keep interactive targets ≥ 44px. **Don't** invent off-scale layout values or introduce horizontal page scroll (the mobile co-op rail is the one bounded exception).
- **Do keep rectangle radius ≤ 6px** and carry geometry via hex/chamfer clip-paths. **Don't** use soft 12–16px rounds, and **don't** chamfer all four corners.

### Effects & Interaction

- **Do spend glow only in the four sanctioned places** (gold CTA hover, co-op badge, newly-ingested/live edge, scrubber focus). **Don't** add ambient glow, aurora blobs, orbs, scanlines, or cyber-grid floors.
- **Do keep every focus-visible ring** (`secondary` 2px). **Don't** remove an outline without replacing it, or stack a shadow and a glow on one element.
- **Don't auto-play with sound** — auto-play is muted-only and off by default.

### Delivery

- **Do serve pre-transcoded small files on the public share path** — the server is 50 Mbps up; never stream an original to the public (R12). Everything is browser-playable H.264 (guaranteed by the process stage, R4) — the player assumes no exotic codecs.
- **Do keep WCAG AA (4.5:1) for normal text and verify pairings** against § Colors before shipping a new pairing.

---

## Motion & Animation

### Duration & Easing

| Duration | Use |
|----------|-----|
| 120ms | Instant feedback — button press, chip toggle, hover color |
| 200ms | State changes — card hover lift, control bar show/hide, dropdown |
| 300ms | Layout / entrance — dialog, sheet, toast, co-op rail expand |
| 500ms | Reserved — large hero / share-view entrance only |

Exit ≈ 75% of enter (300ms → 225ms).

| Easing | CSS | Use |
|--------|-----|-----|
| ease-out (enter) | `cubic-bezier(0.16, 1, 0.3, 1)` | Elements appearing |
| ease-in (leave) | `cubic-bezier(0.7, 0, 0.84, 0)` | Elements leaving |
| ease-in-out (move) | `cubic-bezier(0.65, 0, 0.35, 1)` | Toggles, position changes, control bar |

Never the bare `ease` keyword — always a named curve.

### Signature Motion

- **Card hover:** `translateY(-2px)` + `shadow-card`, 200ms ease-out. No scale.
- **Play glyph:** fades + scales 0.9→1 on card hover, 200ms.
- **Gold hex spinner:** a hexagon outline rotating, 1s linear infinite — the loading mark.
- **Co-op badge:** a one-time teal glow pulse on first appearance (200ms up, 400ms down), then static.
- **Ingest "processing":** info badge pulses opacity 0.6↔1, 1.5s ease-in-out.
- **Scrubber:** thumb grows 1.2× on grab, 120ms.

### Rules

- **Reduced motion:** honor `prefers-reduced-motion` — crossfade instead of translate/scale, disable decorative motion-glows; **keep** progress indicators (hex spinner, processing pulse). Never animate color alone for status (pair with icon/shape). Stagger feed cards on load `delay: index * 40ms`, capped 400ms (≤10 cards). Auto-hiding controls fade, never slide.

---

## Using This System

1. **Use only defined tokens.** Spacing from the scale, color from the palette, type from the scale, radius from `rounded`. No magic numbers; nearest smaller value if absent.
2. **Map to CSS custom properties.** Every token is a `--sc-*` variable; shadcn/Radix reads them through their `hsl(var(--…))` slots. Bridge these to shadcn's `--background`/`--foreground`/`--primary`/… contract (dark values only). Generate Tailwind/DTCG artifacts with `npx @google/design.md export` — don't hand-write a second token file.
3. **Accessible pairings only.** Text on any colored surface comes from § Colors > Accessible Pairings. On gold or any semantic fill, use `surface-void`. When unsure, `on-surface` on a dark surface is always safe.
4. **Semantic status pattern.** New states follow base / bright (text on dark) / surface (badge bg), paired with an icon and label.
5. **Component defaults.** Undefined component? `surface-container` bg, `rounded.sm`, `md` padding, `on-surface-secondary` body, `outline` hairline, `secondary` focus ring.
6. **Every interactive element** defines hover, focus-visible, active, disabled, and (if it fetches) loading. See § Motion for timing.
7. **Font-role enforcement.** Chakra Petch ALL-CAPS structure; Inter sentence-case body; JetBrains Mono numerics. No exceptions.
8. **Earn the glow.** A glow outside the four sanctioned places needs a rationale logged in DESIGN_RATIONALE.md.
9. **Minimum 44px target** on every clickable element (visual size or hit area).

---

## Design Voice

### Voice

**Confident, clan-native, a little swaggering — never cringe.** Squadcam talks like a teammate in the squad chat who's genuinely stoked about a clip, not a corporate product and not a try-hard "gamer brand." Dry humor over exclamation-point hype.

- **Second person, plural-clan aware** — "your clips", "the squad", "everyone's angles". A shared space, not a solo dashboard.
- **Active, present tense** — "Devon clipped this", "Posted to #clips", not "This clip has been posted".
- **Gamer register, lightly** — "clip", "angle", "moment", "squad", "frag" are fine; avoid forced slang, shoutcasting, or emoji spam. One good line beats a wall of hype.
- **Terse.** People scan. Short labels, short empty-states. The clips are the content; copy gets out of the way.

### Tone by Context

| Context | Tone | Example |
|---------|------|---------|
| Feed / browsing | Easy, confident | "The Feed" · "Latest from the squad" |
| Co-op moment | Hyped, specific | "3 angles on this one" |
| Clip detail | Clean, factual | "Battlefield 6 · 2 days ago · Orion" |
| Ingest / processing | Reassuring, plain | "Processing — this takes a minute." |
| Posted | Satisfying, brief | "Posted to #clips." |
| Error / failure | Honest, low-drama | "Processing failed. It's saved — try again from here." |
| Empty state | Inviting, not apologetic | "No clips yet. Drop one and it shows up here." |
| Loading | Specific | "Loading the feed…" |
| Public share | Neutral, minimal | "Shared from Squadcam" |

### Terminology

One term per concept. Enforce everywhere.

| Concept | Use | Don't use |
|---------|-----|-----------|
| A recorded moment | **clip** | video, recording, footage, media |
| Same-moment multi-user clips | **co-op** / **angles** | related, group, multi-cam, collab |
| A person in the clan | **user** (UI) / **squad** (collective) | member, player, account, teammate |
| The game a clip is from | **game** | title, category |
| Real moment-time of capture | **capture-time** | timestamp, recorded-at, date |
| Send to Slack | **post** | share, publish, send |
| Public external link | **share link** | public link, external link |
| Reverse-chron list | **the feed** | timeline, stream, home, dashboard |
| Pipeline landing | **ingest** (system) / **upload** (user's verb) | import |

### Screen Copy

**Top bar / nav:** Wordmark `SQUADCAM`; Nav "Feed"; Filters trigger "Filter" (+ "N active"); user menu "Profile", "Sign out".

**Feed (R7):** Page title `THE FEED`; optional subhead "Latest from the squad"; chips "Game", "User", "Date", "Clear"; co-op badge `CO-OP · {N}`; card meta `{title}` / `{user} · {game}` / `{relative capture-time}`.

**Clip detail (R8):** Title = clip title (or `{game} · {capture-time}` if untitled); meta `{game} · {relative time} · {user}` + hex avatar; actions "Post to Slack" (gold) / "Posted ✓" · "Copy share link" · "Copy link"; rail header `CO-OP · SAME MOMENT`; rail offset `+{n.n}s` / `−{n.n}s`; player chip "{N} angles".

**Ingest / status (R1–R6):** "Queued" · "Processing…" (+ "HDR → SDR", "encoding") · "Ready" · "Needs a look" (+ `{score}`) · "Posted to {channel}" · "Processing failed".

**Sign-in (R11):** `SQUADCAM` badge; button "Sign in with Tailscale"; helper "You're signing in through the clan's tailnet."

**Public share (R12):** below player `{title}` / `{user} · {game} · {date}`; footer "Shared from Squadcam".

### Error Messages

What happened → what to do. Never blame the user; never lose the clip.

| Situation | Message |
|-----------|---------|
| Processing failed | "Processing failed. The clip's saved — try again from here." |
| Post to Slack failed | "Couldn't post to {channel}. Try again, or copy the link." |
| Video won't play | "This clip won't play here. Try re-processing, or download the original." |
| Share link off | "This share link isn't active." |
| Not signed in | "Sign in through the clan tailnet to view the feed." |
| No filter matches | "No clips match those filters. Clear them to see everything." |
| Share over capacity | "Too many people watching right now — try again in a minute." (50 Mbps up, R12) |
| Server error | "Something broke on our end. Refresh, or try again in a bit." |

### Empty States

Show what the user *can* do, not what's missing.

| Screen | Empty state |
|--------|-------------|
| Feed (no clips) | "No clips yet. Drop one in your Resilio folder and it shows up here." |
| Feed (filtered, none) | "No clips match those filters." + "Clear filters" |
| Co-op rail (solo clip) | (Hide the rail — a solo clip is normal, no "no related clips" message.) |
| A user's clips (none) | "{user} hasn't clipped anything yet." |

### Loading States

Name what's loading; never a bare spinner.

| State | Treatment |
|-------|-----------|
| Feed loading | Skeleton clip cards (`surface-container-high` shimmer), 6–8 placeholders |
| Clip page loading | Player poster + skeleton meta; player loads behind |
| Video buffering | Gold hex spinner over the poster |
| Processing (server-side) | "Processing…" badge with info pulse; card appears in feed when Ready |

### Accessibility Copy

| Element | aria-label |
|---------|-----------|
| Play button | "Play {clip title}" |
| Co-op badge | "{N} angles of this moment" |
| Filter chip (active) | "{Game}, active — remove filter" |
| Post button | "Post {clip title} to Slack" |
| Delete button | "Delete {clip title}" |
| Share link button | "Copy share link for {clip title}" |
| User hex avatar | "{user}" |
| Status badge | "{status}: {clip title}" |
| Scrubber | "Seek — {current} of {duration}" |

- **Describe the action, not the icon** ("Post to Slack", not "paper-plane icon"). **Status is never color-only** — the badge carries an icon + text. **Announce transitions** politely: "Clip processed.", "Posted to #clips.", "Share link copied."
