import { createContext, type MutableRefObject, useContext, useEffect, useRef, useState } from "react";
import { Input } from "@base-ui/react/input";
import {
  ApiError,
  type Clip,
  type ClipEdit,
  type CoopClip,
  deleteClip,
  patchClip,
  postClip,
  sendClipToBros,
  relativeTime,
} from "./api";
import Avatar from "./Avatar";
import ClipInstruct from "./ClipInstruct";
import { IconCheck, IconClose, IconLink, IconShare, IconTrash, IconUsers } from "./icons";
import SyncedPlayer from "./SyncedPlayer";
import TagsRow from "./TagsRow";
import { useDismissOnOutsideOrEscape } from "./useDismiss";
import VideoPlayer from "./VideoPlayer";

type PostState = "idle" | "posting" | "posted";
type BrosState = "idle" | "sending" | "sent";

export const DEFAULT_BROS_LABEL = "the shared channel";
export const BrosLabelContext = createContext<string | undefined>(undefined);

/** DESIGN.md § Error Messages — what happened, then what to do. Never blame the user. */
function postErrorCopy(err: unknown): string {
  const status = err instanceof ApiError ? err.status : 0;
  if (status === 404) return "That clip isn't here anymore. Refresh the feed.";
  if (status === 409) return "This clip isn't ready to post yet.";
  // 503 is Slack unconfigured or unreachable — copying the link is the useful move.
  if (status === 503) return "Couldn't reach Slack. Copy the link, or try again in a bit.";
  return "Couldn't post to Slack. Try again, or copy the link.";
}

/** The server's reason when it sent one (send_to_bros writes human copy), else a fallback. */
function brosErrorCopy(err: unknown, label: string): string {
  if (err instanceof ApiError && err.status !== 0 && !err.message.startsWith("export-bros "))
    return err.message;
  return `Couldn't send to ${label}. Try again.`;
}

function deleteErrorCopy(err: unknown): string {
  const status = err instanceof ApiError ? err.status : 0;
  const detail = err instanceof ApiError ? err.message : "";
  // Three different 409s, told apart by the server's `detail` (ApiError carries it
  // as the message): the id this tab is holding now belongs to a different clip
  // (SQLite reuses rowids), the clip is still being processed, or the clip is
  // being edited (an active edit request) — the last currently shares the
  // "still processing" copy.
  if (status === 409 && detail.includes("clip changed"))
    return "This clip changed. Refresh and try again.";
  if (status === 409) return "Still processing, try again in a minute.";
  // Never claim nothing was removed: a failure after the source unlink leaves
  // the source gone, so the honest ask is a retry.
  if (status === 500) return "Couldn't finish deleting. Try again.";
  return "Couldn't delete the clip.";
}

function saveErrorCopy(err: unknown): string {
  const status = err instanceof ApiError ? err.status : 0;
  if (status === 404) return "That clip isn't here anymore. Refresh the feed.";
  if (status === 422) return "Check your edits — something didn't validate.";
  return "Couldn't save your edits. Try again.";
}

/** The clip player + title/meta/actions/tags block (R8) — shared by ClipModal's
 * overlay chrome and the standalone `/clip/:id` page (C7), so the edit UI
 * (title/caption/user-tags, direction default: any authenticated member edits
 * any clip) lives once and rides both surfaces. `ai_tags` is always read-only —
 * this component can never write it (detection-owned, P3).
 */
export default function ClipDetail({
  clip,
  onPosted,
  onUpdated,
  onDeleted,
  coopCount,
  coopClips,
  dirtyRef,
  brosEnabled = false,
}: {
  clip: Clip;
  onPosted: (ids: number | number[]) => void;
  onUpdated: (clip: Clip) => void;
  /** The clip is gone server-side — the host drops it from the feed and closes
   * whichever surface holds it (App.tsx's applyClipDelete). */
  onDeleted: (id: number) => void;
  /** The true same-moment count for the "N in this fight" chip + blurb. The
   * modal must pass this because `clip.group_size` on a feed-sourced clip is
   * filter-local (coop.py) — an active filter can read it as 1 for a real co-op
   * clip. Omitted where `clip.group_size` is already accurate (the standalone
   * page, whose clip came from getClip); the chip then falls back to it. */
  coopCount?: number;
  /** The hydrated same-moment sibling list, for SyncedPlayer's tile set.
   * ClipModal passes its hydrated `detail` as `clip` and `detail.coop` here;
   * ClipPage passes `clip.coop` (its clip came from getClip). Falls back to
   * `clip.coop` when omitted. */
  coopClips?: CoopClip[];
  /** Written on every render (not via an effect + callback) so a host's
   * close/navigate handler — ClipModal's Escape/scrim, ClipPage's "Back to
   * feed" — can read the latest unsaved-edits state synchronously at click
   * time, without ClipDetail's every keystroke re-rendering its host too. */
  dirtyRef?: MutableRefObject<boolean>;
  /** Show the shared-channel send button (App.tsx's `me.bros_enabled`). */
  brosEnabled?: boolean;
}) {
  // App.tsx provides `me.bros_label` through context, so ClipModal and ClipPage need no extra prop.
  const sharedLabel = useContext(BrosLabelContext) || DEFAULT_BROS_LABEL;
  const angles = coopCount ?? clip.group_size;
  const coop = coopClips ?? clip.coop ?? [];
  const [post, setPost] = useState<PostState>(clip.posted ? "posted" : "idle");
  const [bros, setBros] = useState<BrosState>(clip.bros_sent ? "sent" : "idle");
  const [note, setNote] = useState<{ text: string; kind: "error" | "ok" } | null>(null);

  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftCaption, setDraftCaption] = useState("");
  const [draftTags, setDraftTags] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState("");
  const [saving, setSaving] = useState(false);

  // An edit request (ClipInstruct) holds Edit/Post, and Delete while it runs.
  // The backend 409s Post (export) and Delete while an edit request is active, and
  // a disabled control explains itself better than an error; PATCH (Edit) does not
  // 409, so Edit is held by the UI alone.
  const [instructActive, setInstructActive] = useState(false);
  const [instructRunning, setInstructRunning] = useState(false);

  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const confirmWrapRef = useRef<HTMLDivElement>(null);
  const cancelDeleteRef = useRef<HTMLButtonElement>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement>(null);

  // ClipDetail's host (ClipModal, the standalone page) can swap `clip` under an
  // already-mounted instance — e.g. re-selecting a different feed card, or a
  // successful save's onUpdated round-trip — so post/edit state must resync
  // off the clip identity, not just on first mount.
  useEffect(() => {
    setPost(clip.posted ? "posted" : "idle");
    setBros(clip.bros_sent ? "sent" : "idle");
    setEditing(false);
  }, [clip.id, clip.posted, clip.bros_sent]);

  // Unsaved-edits guard (peer review): a pending, not-yet-Enter'd tagInput
  // counts as dirty too — otherwise typing a tag and immediately hitting
  // Escape/Back would discard it with no prompt, same silent loss as a save
  // that dropped it (item 6, below, is the save-time half of that).
  const tagsChanged =
    draftTags.length !== clip.tags.length || draftTags.some((t) => !clip.tags.includes(t));
  const dirty =
    editing &&
    (draftTitle !== clip.title ||
      draftCaption !== (clip.caption ?? "") ||
      tagInput.trim() !== "" ||
      tagsChanged);
  if (dirtyRef) dirtyRef.current = dirty;

  const startEdit = () => {
    setDraftTitle(clip.title);
    setDraftCaption(clip.caption ?? "");
    setDraftTags(clip.tags);
    setTagInput("");
    setNote(null);
    setEditing(true);
  };

  const cancelEdit = () => {
    setEditing(false);
    setTagInput("");
  };

  const addTag = () => {
    const t = tagInput.trim();
    setTagInput("");
    if (!t || draftTags.includes(t)) return;
    setDraftTags((tags) => [...tags, t]);
  };

  const removeTag = (t: string) => setDraftTags((tags) => tags.filter((x) => x !== t));

  const save = async () => {
    const title = draftTitle.trim();
    if (!title) return;
    // Fold a pending, not-yet-Enter'd tagInput into the payload (peer review)
    // — type a tag then immediately click Save (no blur, no Enter) must not
    // silently drop it. addTag()'s own dedupe logic, inlined since this runs
    // synchronously ahead of the tags actually going into state.
    const pending = tagInput.trim();
    const tags = pending && !draftTags.includes(pending) ? [...draftTags, pending] : draftTags;
    setSaving(true);
    setNote(null);
    const body: ClipEdit = {
      title,
      caption: draftCaption.trim() || null,
      tags,
    };
    try {
      const updated = await patchClip(clip.id, body);
      onUpdated(updated);
      setEditing(false);
      setTagInput("");
    } catch (err) {
      setNote({ text: saveErrorCopy(err), kind: "error" });
    } finally {
      setSaving(false);
    }
  };

  // Closing without deleting hands focus back to the Delete trigger, because the
  // popover unmounts from under the focused control and focus would otherwise
  // fall to <body> — inside the modal that means tabbing back through the whole
  // player to return. A successful delete unmounts the surface, so it skips this.
  const dismissConfirm = () => {
    setConfirming(false);
    deleteTriggerRef.current?.focus();
  };

  // Shared popover dismissal (outside mousedown / Escape). The hook captures
  // Escape and stops it, so Base UI's dialog dismissal never sees the key and
  // the modal stays open.
  useDismissOnOutsideOrEscape(confirmWrapRef, confirming, dismissConfirm);

  // Focus lands on the least-destructive control (Primer / Reach
  // leastDestructiveRef), never on the confirm button — a stray Enter right
  // after opening must not delete the clip.
  useEffect(() => {
    if (confirming) cancelDeleteRef.current?.focus();
  }, [confirming]);

  const doDelete = async () => {
    setDeleting(true);
    setNote(null);
    try {
      // The filename is the server's guard against SQLite rowid reuse: a stale
      // tab holding a recycled id gets a 409 instead of deleting a stranger's clip.
      await deleteClip(clip.id, clip.original_filename ?? "");
      onDeleted(clip.id);
    } catch (err) {
      // 404 is success from the user's seat: the clip is already gone (their own
      // double-click, or someone else's delete), so drop it locally all the same.
      if (err instanceof ApiError && err.status === 404) onDeleted(clip.id);
      else {
        setNote({ text: deleteErrorCopy(err), kind: "error" });
        deleteTriggerRef.current?.focus(); // same reason as dismissConfirm — the focused confirm button is about to unmount
      }
    } finally {
      setConfirming(false);
      setDeleting(false);
    }
  };

  const doPost = async () => {
    setPost("posting");
    setNote(null);
    try {
      const res = await postClip(clip.id);
      setPost("posted");
      onPosted(res.posted_ids);
      if (res.status === "already_posted") setNote({ text: "Already in Slack.", kind: "ok" });
    } catch (err) {
      setPost("idle");
      setNote({ text: postErrorCopy(err), kind: "error" });
    }
  };

  // Only this clip flips to sent; co-op siblings show theirs on next load.
  const doSendBros = async () => {
    setBros("sending");
    setNote(null);
    try {
      const res = await sendClipToBros(clip.id);
      // A partial send keeps the button: sending again retries the missing angles.
      setBros(res.status === "partial" ? "idle" : "sent");
      setNote({ text: res.message, kind: res.status === "partial" ? "error" : "ok" });
    } catch (err) {
      setBros("idle");
      setNote({ text: brosErrorCopy(err, sharedLabel), kind: "error" });
    }
  };

  // Always the feed's `?clip=` deep link (what Slack cards use), not the
  // standalone `/clip/:id` path — this runs from both surfaces, and the current
  // pathname would otherwise leak the standalone route in here. When R12 public
  // share links land (2.5), Share swaps this for the public `/s/:token` URL.
  const clipShareUrl = () => {
    const url = new URL(window.location.href);
    url.pathname = "/";
    url.searchParams.set("clip", String(clip.id));
    return url.toString();
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(clipShareUrl());
      setNote({ text: "Link copied.", kind: "ok" });
    } catch {
      setNote({ text: "Couldn't copy — the link is in the address bar.", kind: "error" });
    }
  };

  // Share (G6) — the OS share sheet via the Web Share API where available
  // (mobile, and desktop Chrome/Safari), falling back to copy where it isn't.
  // A user-cancelled share (AbortError) is silent — not an error to surface.
  const share = async () => {
    const url = clipShareUrl();
    if (navigator.share) {
      try {
        await navigator.share({ title: clip.title, url });
        return;
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        // any other share failure falls through to the copy fallback below
      }
    }
    try {
      await navigator.clipboard.writeText(url);
      setNote({ text: "Link copied to share.", kind: "ok" });
    } catch {
      setNote({ text: "Couldn't share — the link is in the address bar.", kind: "error" });
    }
  };

  const meta = [clip.game, relativeTime(clip.capture_time_utc), clip.user]
    .filter(Boolean)
    .join(" · ");

  return (
    <>
      <div className={`cv__frame${angles > 1 ? " cv__frame--sync" : ""}`}>
        {angles > 1 ? (
          // The synced player IS the angles UI (coop-synced-player-build-brief.md
          // decision) — no CoopRail alongside it on this surface (ClipModal.tsx /
          // ClipPage.tsx no longer render one when this branch is live).
          <SyncedPlayer clip={clip} coop={coop} onUpdated={onUpdated} />
        ) : (
          <VideoPlayer
            src={clip.rendition_url ?? undefined}
            poster={clip.thumbnail_url ?? undefined}
            downloadName={clip.title}
            originalSrc={clip.original_url ?? undefined}
            originalDownloadName={clip.original_filename ?? undefined}
          />
        )}
        {/* "N in this fight" (G5) — the co-op count on the player, teal like the
            rail and feed badge. Uses `angles` (coopCount ?? group_size) so it's
            accurate in the modal even under an active feed filter. */}
        {angles > 1 && (
          <span className="cv__vchip">
            <IconUsers />
            {angles} in this fight
          </span>
        )}
      </div>

      <div className="cv__meta">
        {editing ? (
          <Input
            id="clip-detail-title"
            className="cv__ttl cv__title-input"
            value={draftTitle}
            onValueChange={(next) => setDraftTitle(next)}
            aria-label="Clip title"
          />
        ) : (
          <h2 className="cv__ttl" id="clip-detail-title">
            {clip.display_title ?? clip.title}
          </h2>
        )}

        <div className="cv__sub">
          <Avatar name={clip.user} size={28} />
          <span>{meta}</span>
          {!editing && <TagsRow tags={clip.tags} aiTags={clip.ai_tags} />}
        </div>

        {/* Same-fight blurb (G5) — one line of co-op context. The rail is gone
            from this surface (SyncedPlayer is the angles UI, build brief), so
            this points at the player's own foreground-audio switch instead of
            a "open another angle from the rail" nudge that's no longer true. */}
        {angles > 1 && (
          <p className="cv__coop-blurb">
            Same fight, {angles} angles — captured within moments of each other. Switch foreground audio
            above to hear each POV.
          </p>
        )}

        {!editing && (
          <div className="cv__quicklinks">
            <button
              type="button"
              className="filters__clear"
              onClick={startEdit}
              disabled={instructActive}
            >
              Edit
            </button>
          </div>
        )}

        {editing ? (
          <>
            <textarea
              className="cv__caption cv__caption-input"
              value={draftCaption}
              onChange={(e) => setDraftCaption(e.target.value)}
              placeholder="Add a caption…"
              rows={3}
              aria-label="Clip caption"
            />

            <div className="cv__tags-edit">
              {draftTags.map((t) => (
                <span key={t} className="tag-pill tag-pill--removable">
                  {t}
                  <button
                    type="button"
                    className="tag-pill__remove"
                    onClick={() => removeTag(t)}
                    aria-label={`Remove tag ${t}`}
                  >
                    <IconClose size={10} />
                  </button>
                </span>
              ))}
              <Input
                className="cv__tag-input"
                value={tagInput}
                onValueChange={(next) => setTagInput(next)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addTag();
                  }
                }}
                onBlur={addTag}
                placeholder="Add tag…"
                aria-label="Add a tag"
              />
            </div>
            {clip.ai_tags.length > 0 && <TagsRow tags={[]} aiTags={clip.ai_tags} />}

            <div className="cv__actions">
              <button
                className="btn btn--primary"
                onClick={save}
                disabled={saving || draftTitle.trim() === ""}
              >
                {saving ? "Saving…" : "Save"}
              </button>
              <button className="btn btn--secondary" onClick={cancelEdit} disabled={saving}>
                Cancel
              </button>
            </div>
          </>
        ) : (
          <>
            {clip.caption && <p className="cv__caption">{clip.caption}</p>}

            <div className="cv__actions">
              {post === "posted" ? (
                <span className="btn btn--posted">
                  <IconCheck />
                  Posted
                </span>
              ) : (
                <button
                  className="btn btn--primary"
                  onClick={doPost}
                  disabled={post === "posting" || instructActive}
                  aria-label={`${clip.posted_stale ? "Post again" : "Post"} ${clip.title} to Slack`}
                >
                  {/* Posted before its last edit: say so, matching the Slack card. */}
                  {post === "posting" ? "Posting…" : clip.posted_stale ? "Post again" : "Post to Slack"}
                </button>
              )}
              {brosEnabled &&
                (bros === "sent" ? (
                  <span className="btn btn--posted">
                    <IconCheck />
                    In {sharedLabel}
                  </span>
                ) : (
                  <button
                    className="btn btn--secondary"
                    onClick={doSendBros}
                    disabled={bros === "sending" || instructActive}
                    aria-label={`Send ${clip.title} to ${sharedLabel}`}
                  >
                    {bros === "sending"
                      ? "Sending…"
                      : clip.bros_sent_stale
                        ? `Send again to ${sharedLabel}`
                        : `Send to ${sharedLabel}`}
                  </button>
                ))}
              <button
                className="btn btn--secondary"
                onClick={copyLink}
                aria-label={`Copy link for ${clip.title}`}
              >
                <IconLink />
                Copy link
              </button>
              <button
                className="btn btn--secondary"
                onClick={share}
                aria-label={`Share ${clip.title}`}
              >
                <IconShare />
                Share
              </button>
              <div className="cv__confirm-wrap" ref={confirmWrapRef}>
                <button
                  type="button"
                  className="btn btn--danger"
                  ref={deleteTriggerRef}
                  onClick={() => setConfirming((c) => !c)}
                  disabled={post === "posting" || deleting || instructRunning}
                  aria-expanded={confirming}
                  aria-label={`Delete ${clip.title}`}
                >
                  <IconTrash />
                  Delete
                </button>
                {confirming && (
                  <div className="cv__confirm" role="dialog" aria-label="Confirm delete">
                    <p className="cv__confirm-copy">
                      Delete this clip? The original file is removed from the owner's capture
                      PC too. Slack posts stay.
                    </p>
                    <div className="cv__confirm-actions">
                      <button
                        type="button"
                        className="btn btn--secondary"
                        ref={cancelDeleteRef}
                        onClick={dismissConfirm}
                        disabled={deleting}
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        className="btn btn--danger is-filled"
                        onClick={doDelete}
                        disabled={deleting}
                      >
                        {deleting ? "Deleting…" : "Delete"}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>

            <ClipInstruct
              key={clip.id}
              clip={clip}
              onUpdated={onUpdated}
              onActiveChange={(active, running) => {
                setInstructActive(active);
                setInstructRunning(running);
              }}
            />
          </>
        )}

        <p className="cv__note" role="status">
          {note && <span className={`cv__note-${note.kind}`}>{note.text}</span>}
        </p>
      </div>
    </>
  );
}
