// Monoline 24-grid icons, one voice: 2px stroke, currentColor, round caps/joins.
// Play is the one filled glyph (a play triangle only reads as solid).

type IconProps = { size?: number };

const stroke = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round",
  strokeLinejoin: "round",
} as const;

export function IconClose({ size = 20 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

export function IconLink({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M10 13a5 5 0 0 0 7 0l2-2a5 5 0 0 0-7-7l-1 1M14 11a5 5 0 0 0-7 0l-2 2a5 5 0 0 0 7 7l1-1" />
    </svg>
  );
}

export function IconCheck({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke} strokeWidth={2.4}>
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

export function IconSearch({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <circle cx="11" cy="11" r="7" />
      <path d="M21 21l-4-4" />
    </svg>
  );
}

export function IconPlay({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M8 5v14l11-7z" />
    </svg>
  );
}

export function IconPause({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M7 5h4v14H7zM13 5h4v14h-4z" />
    </svg>
  );
}

export function IconVolume({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M4 10v4h4l5 4V6L8 10z" />
      <path d="M17 9a4.5 4.5 0 0 1 0 6M19.5 6.5a8 8 0 0 1 0 11" />
    </svg>
  );
}

export function IconVolumeOff({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M4 10v4h4l5 4V6L8 10zM19 9l-6 6M13 9l6 6" />
    </svg>
  );
}

export function IconFullscreen({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M9 4H4v5M15 4h5v5M9 20H4v-5M20 15v5h-5" />
    </svg>
  );
}

export function IconFullscreenExit({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M9 4v5H4M15 4v5h5M9 20v-5H4M20 15h-5v5" />
    </svg>
  );
}

export function IconDownload({ size = 18 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M12 4v11M8 11l4 4 4-4M5 20h14" />
    </svg>
  );
}

/** Share — three linked nodes (G6). Distinct from IconLink (copy). */
export function IconShare({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <circle cx="18" cy="5" r="2.5" />
      <circle cx="6" cy="12" r="2.5" />
      <circle cx="18" cy="19" r="2.5" />
      <path d="M8.2 10.8 15.8 6.2M8.2 13.2l7.6 4.6" />
    </svg>
  );
}

/** Expand to full page (G8) — diagonal out-arrows. */
export function IconExpand({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7" />
    </svg>
  );
}

/** Trash — the destructive action in the clip detail action row. */
export function IconTrash({ size = 16 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <path d="M4 7h16M10 7V4h4v3M9 11v7M15 11v7" />
      <path d="M6 7l1 13h10l1-13" />
    </svg>
  );
}

/** Co-op signal — two figures, for the "N in this fight" chip (G5). */
export function IconUsers({ size = 14 }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...stroke}>
      <circle cx="9" cy="8" r="3.2" />
      <path d="M3.5 19a5.5 5.5 0 0 1 11 0" />
      <path d="M16 5.4a3.2 3.2 0 0 1 0 6M18 19a5.5 5.5 0 0 0-3-4.9" />
    </svg>
  );
}

/** The brand hex mark — nested hexagons, gold on gold-strong (§ Shapes). */
export function LogoMark({ size = 22 }: IconProps) {
  return (
    <svg
      width={size}
      height={(size * 24) / 22}
      viewBox="0 0 22 24"
      fill="none"
      aria-hidden="true"
      style={{ color: "var(--sc-primary)" }}
    >
      <path d="M11 1.5 20 6.75v10.5L11 22.5 2 17.25V6.75z" stroke="currentColor" strokeWidth="1.6" />
      <path
        d="M11 6 15.5 8.6v5.2L11 16.4 6.5 13.8V8.6z"
        strokeWidth="1.3"
        style={{ stroke: "var(--sc-primary-strong)" }}
      />
    </svg>
  );
}

/** The loading mark (DESIGN.md § Motion): a hexagon outline, the logo's pointy-top
 * shape, with a gap in the stroke so the 1s rotation reads as motion (a closed
 * regular hexagon looks nearly still as it turns). Spins via `.sc-hex-spin`. */
export function HexSpinner({ size = 16 }: IconProps) {
  return (
    <svg
      className="sc-hex-spin"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      {...stroke}
      // Perimeter is 60 (six sides of 10): 40 drawn, 20 open.
      strokeDasharray="40 20"
    >
      <path d="M12 2 20.66 7v10L12 22l-8.66-5V7z" />
    </svg>
  );
}
