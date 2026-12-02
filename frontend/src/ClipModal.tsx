import { Dialog } from "@base-ui/react/dialog";
import { useCallback, useEffect, useRef, useState } from "react";
import { type Clip, getClip } from "./api";
import ClipDetail from "./ClipDetail";
import { IconClose, IconExpand } from "./icons";

export default function ClipModal({
  clip,
  onClose,
  onPosted,
  onUpdated,
  onDeleted,
  onViewFullPage,
  // Kept in the prop contract (App.tsx still passes it) even though nothing
  // in this component calls it anymore — its only caller was CoopRail's
  // onSelect, and the co-op detail surface no longer renders a rail
  // (build brief: SyncedPlayer IS the angles UI). Leaving App.tsx's wiring
  // alone rather than clawing this prop back through a file outside this
  // change's ownership; `_` marks it deliberately unused.
  onSelectRelated: _onSelectRelated,
  brosEnabled,
}: {
  clip: Clip;
  onClose: () => void;
  onPosted: (ids: number | number[]) => void;
  onUpdated: (clip: Clip) => void;
  onDeleted: (id: number) => void;
  onViewFullPage: (id: number) => void;
  onSelectRelated: (id: number) => void;
  brosEnabled: boolean;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  // Captured on the first render, before Dialog moves focus to the panel, so a
  // scrim click (which focuses the viewport) still returns to the opening card.
  const returnFocusRef = useRef<HTMLElement | null>(null);
  if (returnFocusRef.current === null && document.activeElement instanceof HTMLElement) {
    returnFocusRef.current = document.activeElement;
  }
  // ClipDetail writes its dirty (unsaved-edits) state here on every render.
  // The dialog close path reads it at click/keypress time.
  const dirtyRef = useRef(false);

  // The synced player (build brief; SyncedPlayer.tsx) needs the same-moment
  // list, which the feed row this modal usually opens from does NOT carry.
  // Hydrate the FULL detail clip, not just its coop list: feed rows carry
  // neither `coop` NOR `sync_offset_s` (both detail-only, api.ts). SyncedPlayer
  // needs the self clip's own `sync_offset_s` to place it on the shared
  // timeline — hydrating only `coop` left it undefined → `?? 0`, collapsing
  // every angle onto the same start (2026-08-31 bug: a later-starting clip
  // played from the beginning instead of waiting for its window). Gate on
  // EITHER field being absent, not `group_size` (feed counts are filter-local,
  // coop.py). `detail` starts as the feed clip so the modal opens instantly,
  // then swaps to the full shape once the fetch lands. A clip already carrying
  // both (a related-clip swap, which fetches the full clip) skips the fetch; a
  // genuinely-solo clip just gets an empty coop back and the player never
  // mounts (angles stays 1).
  const [detail, setDetail] = useState<Clip>(clip);
  useEffect(() => {
    setDetail(clip);
    if (clip.coop === undefined || clip.sync_offset_s === undefined) {
      let live = true;
      getClip(clip.id)
        .then((full) => live && setDetail(full))
        .catch(() => {
          /* leave the feed clip in place — meta still works without the player */
        });
      return () => {
        live = false;
      };
    }
  }, [clip.id, clip.coop, clip.sync_offset_s]);
  const coop = detail.coop ?? [];

  // "Full page" (G8) — navigate from the `?clip=` modal to the standalone
  // `/clip/:id` page. Same dirty-edit guard as close: a navigation
  // away from unsaved edits.
  const requestFullPage = useCallback(() => {
    if (dirtyRef.current && !window.confirm("Discard your unsaved edits?")) return;
    onViewFullPage(clip.id);
  }, [onViewFullPage, clip.id]);

  return (
    <Dialog.Root
      open
      onOpenChange={(next, details) => {
        if (next) return;
        if (dirtyRef.current && !window.confirm("Discard your unsaved edits?")) {
          details.cancel();
          return;
        }
        onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Viewport className="cv">
          <Dialog.Popup
            ref={panelRef}
            className="cv__panel"
            initialFocus={panelRef}
            finalFocus={returnFocusRef}
            aria-labelledby="clip-detail-title"
          >
            <div className="cv__head">
              <span className="cv__label">Now playing</span>
              <div className="cv__head-actions">
                <button
                  type="button"
                  className="cv-expand"
                  onClick={requestFullPage}
                  aria-label="Open full page"
                >
                  <IconExpand />
                  Full page
                </button>
                <Dialog.Close className="cv__close" aria-label="Close">
                  <IconClose />
                </Dialog.Close>
              </div>
            </div>

            {/* Single column now that a co-op clip renders <SyncedPlayer> instead
                of a rail (build brief: "the synced player IS the angles UI" — no
                same-fight rail beside it). CoopRail.tsx stays in the tree but is no
                longer mounted on this surface. */}
            <div className="cv__grid">
              <div className="cv__main">
                {/* key=clip.id remounts ClipDetail on a related-clip swap, so a
                    fresh clip gets fresh post/edit state and any in-flight
                    post/save from the previous clip lands on an unmounted instance
                    (dropped) instead of mutating the new clip's view (peer review). */}
                <ClipDetail
                  key={clip.id}
                  clip={detail}
                  onPosted={onPosted}
                  brosEnabled={brosEnabled}
                  onUpdated={onUpdated}
                  onDeleted={onDeleted}
                  // Hydrated same-moment count (partners + this clip), so the chip +
                  // blurb are accurate under a feed filter where clip.group_size lies.
                  coopCount={coop.length > 0 ? coop.length + 1 : undefined}
                  // SyncedPlayer's tile list — `coop` here is `detail.coop` from the
                  // hydrated detail (setDetail above), NOT the `clip` prop's coop,
                  // which a feed row doesn't carry.
                  coopClips={coop}
                  dirtyRef={dirtyRef}
                />
              </div>
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
