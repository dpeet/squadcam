import { useRef } from "react";
import type { Clip } from "./api";
import ClipDetail from "./ClipDetail";

/** The standalone `/clip/:id` view (C7, DESIGN.md § Clip Detail lines 527-539) —
 * the same player/meta/actions/tags block as the modal, full-page instead of an
 * overlay. A co-op clip renders <SyncedPlayer> (via ClipDetail) instead of the
 * old rail-beside-player layout — the player IS the angles UI (build brief),
 * so this is single-column now. Deliberately NOT the R12 public-share layout
 * (that's chrome-free/outside-tailnet); this keeps the normal top bar via
 * App.tsx.
 */
export default function ClipPage({
  clip,
  onPosted,
  onUpdated,
  onDeleted,
  onBack,
  // Kept in the prop contract (App.tsx still passes openClipPage here) even
  // though nothing in this component calls it anymore — its only caller was
  // CoopRail's onSelect, and this surface no longer renders a rail. Leaving
  // App.tsx's wiring alone rather than clawing this prop back through a file
  // outside this change's ownership; `_` marks it deliberately unused.
  onSelectRelated: _onSelectRelated,
  brosEnabled,
}: {
  clip: Clip;
  onPosted: (ids: number | number[]) => void;
  onUpdated: (clip: Clip) => void;
  onDeleted: (id: number) => void;
  onBack: () => void;
  onSelectRelated: (id: number) => void;
  brosEnabled: boolean;
}) {
  // ClipDetail writes its dirty (unsaved-edits) state here on every render —
  // Back reads it at click time (peer review guard).
  const dirtyRef = useRef(false);

  const requestBack = () => {
    if (dirtyRef.current && !window.confirm("Discard your unsaved edits?")) return;
    onBack();
  };

  return (
    <main className="page clip-page">
      <button type="button" className="clip-page__back" onClick={requestBack}>
        <span aria-hidden="true">←</span> Back to feed
      </button>

      <div className="clip-page__grid">
        <div className="clip-page__main">
          {/* key=clip.id: fresh state per clip + drops in-flight post/save from a
              previous clip onto an unmounted instance (peer review). */}
          <ClipDetail
            key={clip.id}
            clip={clip}
            onPosted={onPosted}
            brosEnabled={brosEnabled}
            onUpdated={onUpdated}
            onDeleted={onDeleted}
            // `clip` here is always the getClip-hydrated detail response
            // (App.tsx's pageClip), so `clip.coop` is already the real list —
            // no separate hydration step needed the way ClipModal has one.
            coopClips={clip.coop}
            dirtyRef={dirtyRef}
          />
        </div>
      </div>
    </main>
  );
}
