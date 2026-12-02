import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  autoEdit,
  type Clip,
  createEditRequest,
  type EditRequest,
  getClip,
  getLatestEditRequest,
  retryEditRequest,
  undoTrim,
} from "./api";
import { HexSpinner } from "./icons";

/** Poll cadence while a request is queued/running: a reanalysis takes a minute
 * or two, so 4s reads as live without hammering `.../latest` (the backend logs
 * that route at DEBUG for the same reason). */
const POLL_MS = 4000;

/** Mirrors the backend's NOTE_MAX_CHARS (clip_edit.py). */
const NOTE_MAX_CHARS = 500;

const isActiveStatus = (req: EditRequest | null) =>
  req?.status === "queued" || req?.status === "running";

/** The working button's label: the backend's current stage ("Pulling 40
 * frames…"), refreshed on every poll. "Working…" covers a running row with no
 * stage yet (claimed by a backend from before stages). */
function workingLabel(sending: boolean, req: EditRequest | null): string {
  if (sending) return "Sending…";
  if (req?.status === "queued") return "Queued…";
  return req?.stage_label ?? "Working…";
}

/** A failed request whose trim landed but whose analysis didn't — the backend's
 * `blocking_request` still refuses Post and a new request until a retry finishes
 * it, so the box reports itself active and Post stays disabled. Delete is
 * allowed (the backend refuses it only while a request is queued or running). */
const isBlockingFailure = (req: EditRequest | null) =>
  req?.status === "failed" &&
  !!(req.result?.trim_applied || req.result?.restored) &&
  !req.result?.reanalyzed;

/** DESIGN.md § Error Messages — what happened, then what to do. The server's
 * 409/422/503 details are already human copy, so those pass through. */
function sendErrorCopy(err: unknown): string {
  const status = err instanceof ApiError ? err.status : 0;
  const detail = err instanceof ApiError ? err.message : "";
  if (status === 404) return "That clip isn't here anymore. Refresh the feed.";
  if (status === 409 && detail.includes("clip changed"))
    return "This clip changed. Refresh and try again.";
  if (status === 409 && detail.includes("still processing"))
    return "Still processing, try again in a minute.";
  if (status === 409 && detail.includes("already running"))
    return "An edit is already running for this clip.";
  if ((status === 409 || status === 422 || status === 503) && !detail.startsWith("/api/"))
    return detail;
  return "Couldn't send that. Try again in a bit.";
}

/** The clip view's natural-language box (clip-reanalyze): the owner says what
 * matters about the clip and the AI rewrites the title/caption and re-picks the
 * poster around it, or asks for a trim ("keep 10–18s"), which the backend parses
 * and runs with no confirm step (D1) — so the exact span shows while it runs and
 * after. */
export default function ClipInstruct({
  clip,
  onUpdated,
  onActiveChange,
}: {
  clip: Clip;
  onUpdated: (clip: Clip) => void;
  /** `active`: a request holds Edit and Post (one in flight, or a failed trim
   * that still needs its retry). `running`: one is in flight, which also holds
   * Delete, the only case the backend refuses a delete for. */
  onActiveChange: (active: boolean, running: boolean) => void;
}) {
  const [req, setReq] = useState<EditRequest | null>(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState<{ text: string; kind: "error" | "ok" } | null>(null);

  // Callbacks via refs, because hosts pass inline arrows and re-running the
  // polling effect on every host render would reset its timer.
  const onUpdatedRef = useRef(onUpdated);
  onUpdatedRef.current = onUpdated;
  const onActiveChangeRef = useRef(onActiveChange);
  onActiveChangeRef.current = onActiveChange;

  // On mount: pick up a request already in flight (from Slack, another tab, or
  // before a reload), and keep a failed request's note so it can be re-sent.
  useEffect(() => {
    let cancelled = false;
    getLatestEditRequest(clip.id)
      .then((latest) => {
        if (cancelled) return;
        setReq(latest);
        if (latest?.status === "failed") setDraft(latest.note);
      })
      .catch(() => {
        // A failed first read leaves the box usable; the send path reports errors.
      });
    return () => {
      cancelled = true;
    };
  }, [clip.id]);

  // Poll while queued/running; stops on a terminal status and on unmount.
  const reqId = req?.id;
  const polling = isActiveStatus(req);
  useEffect(() => {
    if (!polling) return;
    let cancelled = false;
    let timer = 0;
    const tick = async () => {
      try {
        const latest = await getLatestEditRequest(clip.id);
        if (cancelled) return;
        if (latest?.status === "done") {
          // Refresh the clip BEFORE storing the terminal request, because storing
          // it ends polling and this effect's cleanup would cancel the refresh.
          let note = "Updated.";
          try {
            const fresh = await getClip(clip.id);
            if (cancelled) return;
            onUpdatedRef.current(fresh);
          } catch {
            if (cancelled) return;
            note = "Updated — refresh to see the new copy.";
          }
          setDraft("");
          // A dropped trim's reason line is the news; "Updated." before it read as
          // the cut having happened.
          setNote(latest.trim_dropped ? null : { text: note, kind: "ok" });
        }
        setReq(latest);
        if (isActiveStatus(latest)) timer = window.setTimeout(tick, POLL_MS);
      } catch {
        // A dropped poll isn't a failed request; try again next tick.
        if (!cancelled) timer = window.setTimeout(tick, POLL_MS);
      }
    };
    timer = window.setTimeout(tick, POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [clip.id, reqId, polling]);

  const running = sending || isActiveStatus(req);
  const active = running || isBlockingFailure(req);
  useEffect(() => {
    onActiveChangeRef.current(active, running);
  }, [active, running]);
  // Unmount releases the host's disabled controls.
  useEffect(() => () => onActiveChangeRef.current(false, false), []);

  const send = async () => {
    setSending(true);
    setNote(null);
    try {
      setReq(await createEditRequest(clip.id, clip.original_filename ?? "", draft.trim()));
    } catch (err) {
      setNote({ text: sendErrorCopy(err), kind: "error" });
      // Someone else's request is running: show it, so the box polls it.
      if (err instanceof ApiError && err.status === 409 && err.message.includes("already running"))
        getLatestEditRequest(clip.id).then(setReq, () => {});
    } finally {
      setSending(false);
    }
  };

  const undo = async () => {
    setSending(true);
    setNote(null);
    try {
      setReq(await undoTrim(clip.id, clip.original_filename ?? ""));
    } catch (err) {
      setNote({ text: sendErrorCopy(err), kind: "error" });
    } finally {
      setSending(false);
    }
  };

  // The auto editor: Trim / Undo trim queue a request polled like a trim, whose
  // DONE refresh (above) reloads the player on the new rendition URL and duration;
  // Keep whole answers at once with the clip's new `edit`.
  const runAutoEdit = async (action: "apply" | "undo") => {
    setSending(true);
    setNote(null);
    try {
      setReq(await autoEdit(clip.id, clip.original_filename ?? "", action));
    } catch (err) {
      setNote({ text: sendErrorCopy(err), kind: "error" });
    } finally {
      setSending(false);
    }
  };

  const keepWhole = async () => {
    setSending(true);
    setNote(null);
    try {
      const out = await autoEdit(clip.id, clip.original_filename ?? "", "keep");
      onUpdatedRef.current({ ...clip, edit: out.edit });
    } catch (err) {
      setNote({ text: sendErrorCopy(err), kind: "error" });
    } finally {
      setSending(false);
    }
  };

  const retry = async () => {
    if (!req) return;
    setSending(true);
    setNote(null);
    try {
      setReq(await retryEditRequest(clip.id, req.id));
    } catch (err) {
      setNote({ text: sendErrorCopy(err), kind: "error" });
    } finally {
      setSending(false);
    }
  };

  const failed = req?.status === "failed";
  const blocked = isActiveStatus(req) || isBlockingFailure(req);
  // After a failure, re-sending the same note is Retry's job: Retry keeps the
  // request's `dgx_error`, so a second "busy" goes to the fallback (D2), while a
  // new Send starts over and would read "busy" every time. An edited note is a
  // new request, and Retry would ignore the edit. So exactly one of the two is live.
  const edited = draft.trim() !== (req?.note ?? "");
  const trimLine = req?.status === "done" ? req.trim_result : null;
  const auto = clip.edit;
  const proposal = auto?.proposal?.decision === "pending" && auto.proposal_span ? auto.proposal : null;

  return (
    <div className="cv__instruct">
      {/* The auto editor's lines (the DM card shows the same strings): the cut it
          made, with Undo, and a story cut it proposes, with Trim / Keep whole. */}
      {auto?.live && auto.trimmed_text && (
        <div className="cv__actions">
          <p className="cv__instruct-hint">{auto.trimmed_text}</p>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => runAutoEdit("undo")}
            disabled={running || blocked}
          >
            {/* An applied story cut undoes back to the automatic trim first (D2). */}
            {auto.undo_to === "junk" ? "Undo story cut" : "Undo trim"}
          </button>
        </div>
      )}
      {proposal && (
        <div className="cv__actions">
          <p className="cv__instruct-hint">
            Trim to {auto?.proposal_span}?{proposal.story ? ` story: ${proposal.story}` : ""}
          </p>
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => runAutoEdit("apply")}
            disabled={running || blocked}
          >
            Trim
          </button>
          <button type="button" className="btn btn--secondary" onClick={keepWhole} disabled={running || blocked}>
            Keep whole
          </button>
        </div>
      )}
      <textarea
        className="cv__caption cv__caption-input"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        maxLength={NOTE_MAX_CHARS}
        rows={2}
        placeholder="Tell the AI what matters — “the ragdoll at 0:37 is the whole point”"
        aria-label="Tell the AI what matters about this clip, or ask for a trim"
        aria-describedby={`cv-instruct-hint-${clip.id}`}
        // A failed trim that still needs its Retry takes no new note: Send is
        // held and Retry re-runs the stored one.
        disabled={blocked}
      />
      {/* The trim example lives here, not in the placeholder, because a phone-width
          placeholder clipped it and it vanishes once the owner types. */}
      <p className="cv__instruct-hint" id={`cv-instruct-hint-${clip.id}`}>
        Or ask for a trim: “keep 10–18s”. Trims permanently cut the original on the capture PC.
      </p>
      <div className="cv__actions">
        {running ? (
          // Send turns into the progress readout while a request is in flight: the
          // label names the backend's current step, and the box stays locked.
          <button type="button" className="btn btn--secondary btn--working" disabled aria-busy="true">
            <HexSpinner size={16} />
            <span className="btn__label">{workingLabel(sending, req)}</span>
          </button>
        ) : (
          <button
            type="button"
            className="btn btn--secondary"
            onClick={send}
            disabled={active || (failed && !edited)}
          >
            Send
          </button>
        )}
        {failed && (
          <button
            type="button"
            className="btn btn--secondary"
            onClick={retry}
            disabled={sending || edited}
          >
            Retry
          </button>
        )}
        {/* The backend offers Undo right after a trim (or an Undo) while the
            pre-trim backup exists; it restores the original and re-analyzes. */}
        {req?.undo_available && !failed && (
          <button type="button" className="btn btn--secondary" onClick={undo} disabled={running}>
            Undo trim
          </button>
        )}
      </div>
      <p className="cv__note" role="status">
        {/* A send/retry error outranks the stored failure, because it is the
            newer news (a refused retry would otherwise read as nothing happened). */}
        {isActiveStatus(req) ? (
          <span className="cv__note-ok">
            {/* The button names the step; this line keeps the pinned cut (D1 has
                no confirm) and the time to expect. */}
            {/* Apply re-encodes the kept span (~47 s measured live on a software
                encode); Undo only drops the copy. */}
            {req?.kind === "auto_edit"
              ? "Re-encoding the clip. This takes about a minute."
              : req?.kind === "undo_auto_edit"
                ? req.undo_to === "junk"
                  ? "Restoring the automatic trim. This takes about a minute."
                  : "Restoring the whole clip."
                : req?.trim_span
                ? `Trimming to ${req.trim_span}. This takes a minute or two.`
                : "This takes a minute or two."}
          </span>
        ) : note ? (
          <span className={`cv__note-${note.kind}`}>{note.text}</span>
        ) : failed ? (
          <span className="cv__note-error">{req?.error ?? "Couldn't finish that. Try again."}</span>
        ) : null}
        {trimLine && (
          <span className={`${req?.trim_dropped ? "cv__note-error" : "cv__note-ok"} cv__instruct-result`}>
            {trimLine}
          </span>
        )}
      </p>
    </div>
  );
}
