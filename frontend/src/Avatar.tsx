import { initials } from "./api";

/** Hex avatar (§ Shapes). Decorative next to a name; labelled when it stands alone. */
export default function Avatar({
  name,
  size,
  labelled = false,
}: {
  name: string;
  size: 24 | 28 | 32 | 40;
  labelled?: boolean;
}) {
  return (
    <span
      className={`hex hex--${size}`}
      {...(labelled ? { role: "img", "aria-label": name } : { "aria-hidden": true })}
    >
      <span className="hex__face">{initials(name)}</span>
    </span>
  );
}
