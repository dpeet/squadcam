import { type CoopClip, formatOffset } from "./api";
import Avatar from "./Avatar";

/** The same-fight co-op rail (C8/R9, DESIGN.md § Clip Detail) — the other
 * same-moment clips from a different owner. Shared by the standalone `/clip/:id`
 * page (ClipPage) and the watch modal (ClipModal, G3): each host wraps it in its
 * own grid slot via `className` (`clip-page__rail` / `cv__rail`); the panel look
 * (border/bg/padding) and the list styling live once in `.coop-rail-panel` /
 * `.coop-rail`. Renders nothing when there are no co-op siblings — the rail is a
 * co-op feature, not a permanent empty panel (the `:has()` grid rules that
 * collapse the second column key off the wrapper class being absent).
 */
export default function CoopRail({
  coop,
  onSelect,
  className,
}: {
  coop: CoopClip[];
  /** Rail item click — the host decides what "select" means (swap the modal's
   * clip, or navigate to that clip's standalone page) and owns the dirty-edit
   * guard, since a rail click is a navigation away from unsaved edits. */
  onSelect: (id: number) => void;
  /** The host's grid-slot class, appended to the shared `coop-rail-panel` base. */
  className?: string;
}) {
  if (coop.length === 0) return null;
  return (
    <aside
      className={className ? `coop-rail-panel ${className}` : "coop-rail-panel"}
      aria-label="Related clips"
    >
      <h3 className="coop-rail__header">CO-OP · SAME MOMENT</h3>
      <ul className="coop-rail">
        {coop.map((c) => (
          <li key={c.id}>
            <button
              type="button"
              className="coop-rail__item"
              onClick={() => onSelect(c.id)}
              aria-label={`View ${c.title}, ${formatOffset(c.offset_s)} from this clip`}
            >
              <span className="coop-rail__thumb">
                {c.thumbnail_url && <img src={c.thumbnail_url} alt="" loading="lazy" />}
              </span>
              <span className="coop-rail__meta">
                <span className="coop-rail__title">{c.title}</span>
                <span className="coop-rail__user">
                  <Avatar name={c.user} size={24} />
                  <span className="coop-rail__name">{c.user}</span>
                </span>
                <span className="coop-rail__offset">{formatOffset(c.offset_s)}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </aside>
  );
}
