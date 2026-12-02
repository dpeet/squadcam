import { type CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import {
  type Clip,
  type Game,
  formatDuration,
  gameCoverUrl,
  gameTileGradient,
  getClip,
  getFeed,
  getGames,
  getMe,
  initials,
  type Me,
  relativeTime,
} from "./api";
import Avatar from "./Avatar";
import { BrosLabelContext } from "./ClipDetail";
import ClipModal from "./ClipModal";
import ClipPage from "./ClipPage";
import FilterBar, {
  EMPTY_FILTERS,
  filtersAreActive,
  type Filters,
  type Grouping,
  type UserOption,
} from "./FilterBar";
import { IconPlay, LogoMark } from "./icons";
import TagsRow from "./TagsRow";

function ClipCard({
  clip,
  index,
  onOpen,
}: {
  clip: Clip;
  index: number;
  onOpen: (c: Clip) => void;
}) {
  const isCoop = clip.group_size > 1;
  return (
    // Feed cards stagger in at 40ms each, capped at 400ms (§ Motion > Rules).
    <div
      className={isCoop ? "card-wrap is-coop" : "card-wrap"}
      // Stagger delay for the card's entrance (sc-card-in lives on .card, not the
      // wrap — the wrap's `animation` is the hover glow pulse). Custom prop so the
      // delay set here reaches .card via inheritance.
      style={{ "--sc-card-delay": `${Math.min(index, 10) * 40}ms` } as CSSProperties}
    >
      {/* Co-op "deck" (G4): two offset layers faking a stack behind the card,
          painted behind the button by document order (see .deck in styles.scss).
          Decorative — hidden from AT; the "N angles" badge carries the signal. */}
      {isCoop && <div className="deck deck-b" aria-hidden="true" />}
      {isCoop && <div className="deck deck-a" aria-hidden="true" />}
      <button
        className="card"
        onClick={() => onOpen(clip)}
        aria-label={
          clip.group_size > 1
            ? `Play ${clip.title} — ${clip.group_size} angles of this moment`
            : `Play ${clip.title}`
        }
      >
        <div className="card__thumb">
          {clip.thumbnail_url && <img src={clip.thumbnail_url} alt="" loading="lazy" />}
          {clip.game && <span className="card__game">{clip.game}</span>}
          {clip.group_size > 1 && (
            // C8/R9: same-moment group badge — DESIGN.md's player chip copy
            // "{N} angles", reused here for the feed card; the deck layers
            // above (G4) are the stacked-card treatment.
            <span className="card__coop">{clip.group_size} angles</span>
          )}
          {clip.duration_s != null && (
            <span className="card__duration">{formatDuration(clip.duration_s)}</span>
          )}
          <span className="card__play" aria-hidden="true">
            <span>
              <IconPlay />
            </span>
          </span>
        </div>
        <div className="card__body">
          <h3 className="card__ttl" title={clip.title}>
            {clip.display_title ?? clip.title}
          </h3>
          <div className="card__meta">
            <Avatar name={clip.user} size={24} />
            <span className="card__meta-t">
              {clip.user}
              {clip.game ? ` · ${clip.game}` : ""}
            </span>
          </div>
          <TagsRow tags={clip.tags} aiTags={clip.ai_tags} limit={4} />
          <div className="card__time">{relativeTime(clip.capture_time_utc)}</div>
        </div>
      </button>
    </div>
  );
}

/** By-game section banner (G10) — the game's SteamGridDB cover, or a gradient +
 * initials tile when it has none, same fallback shape as the filter chip. */
function SectionCover({ game, gameId }: { game: string; gameId: number | null }) {
  const [broken, setBroken] = useState(false);
  if (gameId == null || broken) {
    return (
      <span
        className="cover-banner cover-banner--tile"
        style={{ background: gameTileGradient(game) }}
      >
        {initials(game)}
      </span>
    );
  }
  return (
    <span className="cover-banner">
      <img src={gameCoverUrl(gameId)} alt="" loading="lazy" onError={() => setBroken(true)} />
    </span>
  );
}

/** Group the feed into per-game sections (G10), preserving the feed's
 * reverse-chron order: sections appear in order of their most-recent clip, and
 * clips stay ordered within each. Game id (for the banner cover) is looked up
 * from the games list by name. */
function groupByGame(
  clips: Clip[],
  games: Game[],
): { game: string; gameId: number | null; clips: Clip[] }[] {
  const idByName = new Map(games.map((g) => [g.name, g.id]));
  const order: string[] = [];
  const bucket = new Map<string, Clip[]>();
  for (const c of clips) {
    const key = c.game ?? "No game";
    if (!bucket.has(key)) {
      bucket.set(key, []);
      order.push(key);
    }
    bucket.get(key)?.push(c);
  }
  return order.map((game) => ({
    game,
    gameId: idByName.get(game) ?? null,
    clips: bucket.get(game) ?? [],
  }));
}

function SkeletonCard() {
  return (
    <div className="card-wrap" aria-hidden="true">
      <div className="card card--skeleton">
        <div className="card__thumb skel" />
        <div className="card__body">
          <div className="skel skel--line skel--ttl" />
          <div className="skel skel--line skel--meta" />
          <div className="skel skel--line skel--time" />
        </div>
      </div>
    </div>
  );
}

function clipIdFromUrl(): number | null {
  const raw = new URLSearchParams(window.location.search).get("clip");
  if (!raw) return null;
  const id = Number(raw);
  return Number.isInteger(id) && id > 0 ? id : null;
}

function urlWithClip(id: number | null): string {
  const url = new URL(window.location.href);
  if (id == null) url.searchParams.delete("clip");
  else url.searchParams.set("clip", String(id));
  return url.pathname + url.search + url.hash;
}

// C7's standalone page route — no router, just a second URL shape this same
// popstate sync recognizes. Distinct from `?clip=` (the modal, and what Slack
// cards link to): backend/app.py serves index.html at this path too, so a
// direct load (bookmark, typed URL) lands here instead of on the bare feed.
//
// Three-way result, not just number|null: a path that isn't `/clip/...` at
// all is `null` (render the feed, unremarkably); `/clip/<digits>` with a
// non-positive or otherwise bad id is `"invalid"` (the backend's `:int`
// route matched — or a non-numeric segment fell through to the SPA fallback,
// which also lands here — but there's still no real clip to show, so this
// renders the page's error state rather than silently showing the feed).
type ClipPathRoute = { id: number } | "invalid" | null;

function clipPathRoute(): ClipPathRoute {
  const m = /^\/clip\/([^/]+)$/.exec(window.location.pathname);
  if (!m) return null;
  const id = Number(m[1]);
  return Number.isInteger(id) && id > 0 ? { id } : "invalid";
}

function urlForClipPage(id: number): string {
  return `/clip/${id}`;
}

// `<input type="date">` gives "yyyy-mm-dd". `new Date("yyyy-mm-dd")` parses a
// date-only string as UTC midnight per the ECMA-262 spec — wrong here, since
// the picker means midnight in the *viewer's* zone. Building the Date from
// numeric y/m/d instead uses the local zone, and .toISOString() then carries
// that offset as an explicit UTC instant (peer review finding: the backend
// only converts tz-aware input correctly, so this must send an aware string,
// not a naive local date).
function localDateStartIso(value: string): string | undefined {
  if (!value) return undefined;
  const [y, m, d] = value.split("-").map(Number);
  return new Date(y, m - 1, d).toISOString();
}

// The exclusive upper bound: local midnight of the *day after* the picked
// date, so the whole selected day is covered without double-counting its
// literal midnight boundary (app.py's feed() now compares date_to with `<`).
function localDateEndExclusiveIso(value: string): string | undefined {
  if (!value) return undefined;
  const [y, m, d] = value.split("-").map(Number);
  return new Date(y, m - 1, d + 1).toISOString(); // Date normalizes day overflow across month/year
}

export default function App() {
  const [clips, setClips] = useState<Clip[] | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState<Clip | null>(null);
  const [attempt, setAttempt] = useState(0);

  // C7 standalone page (/clip/:id): pageClipId drives which clip to fetch;
  // pageClip/pageClipError track that fetch, separately from the feed's.
  // pageRouteInvalid is a bad id (0, negative, non-numeric) — no fetch to
  // make, straight to the error state. Lazy-initialized (not derived in the
  // popstate effect below) so a direct load of /clip/:id renders the
  // standalone page on the first paint, rather than flashing the feed grid
  // until that effect runs.
  const [pageClipId, setPageClipId] = useState<number | null>(() => {
    const route = clipPathRoute();
    return route && route !== "invalid" ? route.id : null;
  });
  const [pageRouteInvalid, setPageRouteInvalid] = useState(() => clipPathRoute() === "invalid");
  const [pageClip, setPageClip] = useState<Clip | null>(null);
  const [pageClipError, setPageClipError] = useState(false);
  const [pageAttempt, setPageAttempt] = useState(0);

  // Render-time mirrors of the two open-surface states, so a long-lived callback
  // (applyClipDelete) can ask "is THIS clip still the one on screen?" at the
  // moment it fires instead of reading a stale render closure.
  const selectedRef = useRef<Clip | null>(null);
  const pageClipRef = useRef<Clip | null>(null);
  selectedRef.current = selected;
  pageClipRef.current = pageClip;

  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  // Only the free-text search debounces (keystroke-driven); chip/date changes
  // are discrete clicks and refetch immediately.
  const [debouncedQ, setDebouncedQ] = useState("");
  const [games, setGames] = useState<Game[]>([]);
  const [users, setUsers] = useState<UserOption[]>([]);
  // Tag filter options (G9) — the union of tags across the unfiltered feed, same
  // derive-once pattern as `users` below (no /api/tags endpoint). A filtered
  // fetch must never shrink this, so it rides the same unfiltered fetch.
  const [allTags, setAllTags] = useState<string[]>([]);
  // Feed layout (G10): flat reverse-chron, or grouped into per-game sections.
  const [grouping, setGrouping] = useState<Grouping>("recent");

  useEffect(() => {
    getMe()
      .then(setMe)
      .catch(() => {});
    getGames()
      .then(setGames)
      .catch(() => {}); // filter bar just renders no game chips
  }, []);

  // User filter options (C6b): there's no /api/users endpoint, so derive the
  // distinct owner set from one unfiltered feed fetch — later, filtered
  // fetches must never shrink this list back down. Keyed on `attempt` (not
  // `[]`) so a failed initial load doesn't permanently lose the filter chips
  // — the same "Try again" retry that re-runs the main feed fetch retries
  // this one too.
  useEffect(() => {
    getFeed()
      .then((cs) => {
        const seen = new Map<number, string>();
        for (const c of cs) {
          // A null owner id can never become a filter chip — it would collide
          // with "no filter selected" (also null) and read as always-active.
          if (c.user_id == null || seen.has(c.user_id)) continue;
          seen.set(c.user_id, c.user);
        }
        setUsers(
          [...seen.entries()]
            .map(([id, name]) => ({ id, name }))
            .sort((a, b) => a.name.localeCompare(b.name)),
        );
        // Tag options (G9) from the same unfiltered fetch — union across clips.
        const tags = new Set<string>();
        for (const c of cs) for (const t of c.tags) tags.add(t);
        setAllTags([...tags].sort((a, b) => a.localeCompare(b)));
      })
      .catch(() => {});
  }, [attempt]);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(filters.q), 300);
    return () => clearTimeout(t);
  }, [filters.q]);

  // Blank the grid (skeleton) only when the query itself changed — the rows on
  // screen no longer answer the new question. A same-query refetch (the
  // post-delete refresh, the error retry) keeps them, because flashing eight
  // skeletons over a feed the user is already reading is worse than a stale
  // badge for one round-trip.
  const feedKey = `${debouncedQ}|${filters.game}|${filters.user}|${filters.dateFrom}|${filters.dateTo}`;
  const shownFeedKeyRef = useRef<string | null>(null);

  useEffect(() => {
    let live = true;
    setError(false);
    if (shownFeedKeyRef.current !== feedKey) setClips(null);
    shownFeedKeyRef.current = feedKey;
    getFeed({
      q: debouncedQ || undefined,
      game: filters.game ?? undefined,
      user: filters.user ?? undefined,
      date_from: localDateStartIso(filters.dateFrom),
      date_to: localDateEndExclusiveIso(filters.dateTo),
    })
      .then((cs) => live && setClips(cs))
      .catch(() => live && setError(true));
    return () => {
      live = false;
    };
  }, [attempt, feedKey, debouncedQ, filters.game, filters.user, filters.dateFrom, filters.dateTo]);

  // Deep link: ?clip=<id> opens the modal (Slack cards link this way); /clip/<id>
  // (C7) renders the standalone page instead. Both are read from the same
  // popstate sync so browser back/forward moves correctly between the feed,
  // the modal, and the standalone page. A path match wins — the standalone
  // page owns the view, so any stray `?clip=` is ignored while it's up.
  useEffect(() => {
    const sync = () => {
      const route = clipPathRoute();

      if (route === "invalid") {
        setSelected(null);
        setPageRouteInvalid(true);
        setPageClipId(null);
        setPageClip(null); // synchronous with the id change — no stale-clip flash (peer review)
        setPageClipError(false);
        return;
      }
      if (route != null) {
        setSelected(null);
        setPageRouteInvalid(false);
        setPageClipId(route.id);
        setPageClip(null); // ditto — cleared in the same tick pageClipId changes, not in the fetch effect
        setPageClipError(false);
        return;
      }

      setPageRouteInvalid(false);
      setPageClipId(null);
      setPageClip(null);
      setPageClipError(false);

      const id = clipIdFromUrl();
      setSelected(null); // clear before fetching — a stale clip must never linger under a new id
      if (id == null) return;
      getClip(id)
        .then((c) => {
          // The URL may have moved on again before this resolved (rapid
          // clicks, fast back/forward) — only apply a response that's still
          // what the address bar is actually asking for.
          if (clipIdFromUrl() === id) setSelected(c);
        })
        .catch(() => {
          if (clipIdFromUrl() === id) {
            setSelected(null);
            // Don't leave a dead `?clip=` deep link sitting in the address bar.
            window.history.replaceState({}, "", urlWithClip(null));
          }
        });
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);

  // The standalone page's own fetch, keyed on pageClipId — separate from the
  // modal's (getClip above) since the two views are never up at once. The
  // sync() above already clears pageClip synchronously when pageClipId
  // changes; this effect's own clear covers the pageAttempt retry path.
  useEffect(() => {
    if (pageClipId == null) return;
    let live = true;
    setPageClip(null);
    setPageClipError(false);
    getClip(pageClipId)
      .then((c) => live && setPageClip(c))
      .catch(() => live && setPageClipError(true));
    return () => {
      live = false;
    };
  }, [pageClipId, pageAttempt]);

  // The id of the most recent in-flight rail-swap fetch (or null when the modal
  // is opened/closed by any other path). A resolving getClip only applies if
  // it's still the latest request AND the modal wasn't closed meanwhile — so
  // rapid B→C swaps can't land on B, and closing mid-fetch can't reopen the
  // modal (peer review).
  const pendingRelatedRef = useRef<number | null>(null);

  const openClip = useCallback((clip: Clip) => {
    pendingRelatedRef.current = null; // a direct open supersedes any in-flight rail fetch
    setSelected(clip);
    window.history.pushState({ clip: clip.id }, "", urlWithClip(clip.id));
  }, []);

  // Co-op rail click inside the modal (G3) — swap to that same-moment clip.
  // Currently unused: ClipModal no longer mounts a rail and ignores
  // onSelectRelated; kept to satisfy its prop contract. The
  // rail item is a lightweight CoopClip (id only), so fetch the full detail
  // shape (carries its own `coop`, so the swapped-in modal's rail is populated
  // immediately). Failure leaves the current modal in place — the rail is a
  // nice-to-have, not a required navigation.
  const selectRelatedInModal = useCallback((id: number) => {
    pendingRelatedRef.current = id;
    getClip(id)
      .then((full) => {
        if (pendingRelatedRef.current !== id) return; // superseded, or the modal was closed
        setSelected(full);
        window.history.pushState({ clip: full.id }, "", urlWithClip(full.id));
      })
      .catch(() => {
        /* keep the current modal — a transient fetch failure isn't worth a state wipe */
      });
  }, []);

  const closeClip = useCallback(() => {
    pendingRelatedRef.current = null; // a resolving rail fetch must not reopen the modal
    setSelected(null);
    window.history.replaceState({}, "", urlWithClip(null));
  }, []);

  // The modal's "View full page" control (C7) — navigates from the `?clip=`
  // modal to the standalone `/clip/:id` page, pushing a real history entry so
  // back returns to the feed-with-modal state. `cameFromApp: true` is read by
  // closeClipPage below: it's how "Back to feed" knows a plain history.back()
  // actually lands back in this app (the entry immediately before this one)
  // rather than off-site or nowhere, for a page that was reached this way
  // versus a direct/bookmarked load (peer review: stamp history.state).
  const openClipPage = useCallback((id: number) => {
    setSelected(null);
    setPageRouteInvalid(false);
    setPageClipId(id);
    setPageClip(null); // synchronous with the id change — see the sync() comment above
    setPageClipError(false);
    window.history.pushState({ clipPage: id, cameFromApp: true }, "", urlForClipPage(id));
  }, []);

  // "Back to feed": history.back() when we know the previous entry is one of
  // this app's own (stamped by openClipPage above) — that's the common case,
  // "View full page" then "Back to feed" — so the browser's forward button
  // still works afterward. A direct/bookmarked load of /clip/:id has no such
  // entry (history.state is whatever the browser gave it, not our stamp), so
  // that case pushes "/" instead of risking history.back() leaving the app.
  const closeClipPage = useCallback(() => {
    const state = window.history.state as { cameFromApp?: boolean } | null;
    if (state?.cameFromApp) {
      window.history.back(); // popstate -> sync() reconciles selected/pageClip* from the resulting URL
      return;
    }
    setPageClipId(null);
    setPageClip(null);
    setPageClipError(false);
    setPageRouteInvalid(false);
    window.history.pushState({ sc: "feed" }, "", "/");
  }, []);

  // Posting is optimistic-free: only a 200 flips the flag, on both the modal/page and the feed row.
  // Co-op: posted_ids may include every sibling so they all read Posted without a refresh.
  const markPosted = useCallback((ids: number | number[]) => {
    const set = new Set(Array.isArray(ids) ? ids : [ids]);
    setSelected((s) => (s && set.has(s.id) ? { ...s, posted: true } : s));
    setPageClip((c) => (c && set.has(c.id) ? { ...c, posted: true } : c));
    setClips((cs) => cs?.map((c) => (set.has(c.id) ? { ...c, posted: true } : c)) ?? cs);
  }, []);

  // An edit (C7) landed via PATCH — thread the fresh clip into whichever
  // surface(s) hold it, same shape as markPosted.
  const applyClipUpdate = useCallback((updated: Clip) => {
    setSelected((s) => (s && s.id === updated.id ? updated : s));
    setPageClip((c) => (c && c.id === updated.id ? updated : c));
    setClips((cs) => cs?.map((c) => (c.id === updated.id ? updated : c)) ?? cs);
    // Fold any newly-added tags into the filter options (G9) — allTags is
    // otherwise only derived on load, so a tag added via edit wouldn't appear in
    // the Tags filter until a refresh. Additive only; a removed tag may leave a
    // stale option, harmless at homelab scale.
    setAllTags((prev) => {
      const next = new Set(prev);
      for (const t of updated.tags) next.add(t);
      return next.size === prev.length ? prev : [...next].sort((a, b) => a.localeCompare(b));
    });
  }, []);

  // A delete (DELETE /api/clips/{id}) landed — applyClipUpdate inverted: drop
  // the row from the feed, then close whichever surface was showing it. The
  // open-surface checks read ref mirrors rather than the render closure, so the
  // callback identity is stable: a delete in flight while the user closes the
  // modal and opens clip B must not close B when it completes. History work
  // (closeClip/closeClipPage) still can't run inside a state updater, which is
  // why the checks sit out here rather than in the setClips callback.
  const applyClipDelete = useCallback(
    (id: number) => {
      setClips((cs) => cs?.filter((c) => c.id !== id) ?? cs);
      if (selectedRef.current?.id === id) closeClip();
      if (pageClipRef.current?.id === id) closeClipPage();
      // Refetch the feed: a deleted co-op member leaves its survivors carrying a
      // stale group_size (the "N angles" badge), which only the server recomputes.
      setAttempt((a) => a + 1);
    },
    [closeClip, closeClipPage],
  );

  // Tag filter (G9) is client-side over the server-fetched feed — a clip must
  // carry every selected tag. `null` (loading) passes through unchanged so the
  // skeleton still shows. The empty-states + render below key off visibleClips,
  // not clips, so an all-filtered-out result reads as "no clips match".
  const visibleClips =
    clips && filters.tags.length > 0
      ? clips.filter((c) => filters.tags.every((t) => c.tags.includes(t)))
      : clips;

  return (
    <BrosLabelContext.Provider value={me?.bros_label}>
      <header className="topbar">
        <span className="brand">
          <LogoMark />
          <span className="wordmark">Squadcam</span>
        </span>
        <div className="topbar__spacer" />
        {me && (
          <span className="topbar__user">
            <span className="topbar__gamertag">{me.gamertag}</span>
            <Avatar name={me.gamertag} size={40} labelled />
          </span>
        )}
      </header>

      {pageClipId != null || pageRouteInvalid ? (
        pageRouteInvalid || pageClipError ? (
          <main className="page">
            <div className="state">
              <p className="state__msg">
                {pageRouteInvalid
                  ? "That link doesn't look right."
                  : "Couldn't load that clip. Refresh, or try again in a bit."}
              </p>
              {!pageRouteInvalid && (
                <button className="btn btn--secondary" onClick={() => setPageAttempt((n) => n + 1)}>
                  Try again
                </button>
              )}
              <button className="btn btn--secondary" onClick={closeClipPage}>
                Back to feed
              </button>
            </div>
          </main>
        ) : // The route id and the fetched clip's id can briefly disagree — e.g.
        // navigating from /clip/1 straight to /clip/2 — since setPageClip(null)
        // above and the fetch's own setPageClip(c) land in different renders.
        // Guarding on identity here (not just truthiness) means that gap
        // always shows the loading state instead of clip 1's stale content.
        pageClip && pageClip.id === pageClipId ? (
          <ClipPage
            clip={pageClip}
            onPosted={markPosted}
            brosEnabled={me?.bros_enabled ?? false}
            onUpdated={applyClipUpdate}
            onDeleted={applyClipDelete}
            onBack={closeClipPage}
            onSelectRelated={openClipPage}
          />
        ) : (
          <main className="page" aria-busy="true" aria-label="Loading the clip" />
        )
      ) : (
        <>
          <main className="page">
            <h1 className="page__title">The Feed</h1>
            <p className="page__subhead">Latest from the squad</p>

            <FilterBar
              games={games}
              users={users}
              allTags={allTags}
              value={filters}
              onChange={setFilters}
              grouping={grouping}
              onGroupingChange={setGrouping}
            />

            {error && (
              <div className="state">
                <p className="state__msg">
                  Something broke on our end. Refresh, or try again in a bit.
                </p>
                <button className="btn btn--secondary" onClick={() => setAttempt((n) => n + 1)}>
                  Try again
                </button>
              </div>
            )}

            {!error && clips === null && (
              <div className="feed" aria-busy="true" aria-label="Loading the feed">
                {Array.from({ length: 8 }, (_, i) => (
                  <SkeletonCard key={i} />
                ))}
              </div>
            )}

            {!error && visibleClips !== null && visibleClips.length === 0 && filtersAreActive(filters) && (
              <div className="state">
                <p className="state__msg">
                  No clips match those filters. Clear them to see everything.
                </p>
                <button className="btn btn--secondary" onClick={() => setFilters(EMPTY_FILTERS)}>
                  Clear filters
                </button>
              </div>
            )}

            {!error && visibleClips !== null && visibleClips.length === 0 && !filtersAreActive(filters) && (
              <div className="state">
                <p className="state__msg">
                  No clips yet. Drop one in your Resilio folder and it shows up here.
                </p>
              </div>
            )}

            {visibleClips && visibleClips.length > 0 && grouping === "recent" && (
              <div className="feed">
                {visibleClips.map((c, i) => (
                  <ClipCard key={c.id} clip={c} index={i} onOpen={openClip} />
                ))}
              </div>
            )}

            {visibleClips && visibleClips.length > 0 && grouping === "game" && (
              <div className="feed-sections">
                {groupByGame(visibleClips, games).map((section) => (
                  <section key={section.game} className="feed-section">
                    <div className="section-head">
                      <SectionCover game={section.game} gameId={section.gameId} />
                      <div className="section-info">
                        <h2 className="section-name">{section.game}</h2>
                        <span className="section-count">
                          {section.clips.length} clip{section.clips.length === 1 ? "" : "s"}
                        </span>
                      </div>
                    </div>
                    <div className="feed">
                      {section.clips.map((c, i) => (
                        <ClipCard key={c.id} clip={c} index={i} onOpen={openClip} />
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            )}
          </main>

          {selected && (
            <ClipModal
              clip={selected}
              onClose={closeClip}
              onPosted={markPosted}
              brosEnabled={me?.bros_enabled ?? false}
              onUpdated={applyClipUpdate}
              onDeleted={applyClipDelete}
              onViewFullPage={openClipPage}
              onSelectRelated={selectRelatedInModal}
            />
          )}
        </>
      )}
    </BrosLabelContext.Provider>
  );
}
