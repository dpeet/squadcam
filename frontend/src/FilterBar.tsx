import { Checkbox } from "@base-ui/react/checkbox";
import { Input } from "@base-ui/react/input";
import { Popover } from "@base-ui/react/popover";
import { Toggle } from "@base-ui/react/toggle";
import { ToggleGroup } from "@base-ui/react/toggle-group";
import { useState } from "react";
import { type Game, gameCoverUrl, gameTileGradient, initials } from "./api";
import { IconSearch } from "./icons";

export interface UserOption {
  id: number;
  name: string;
}

/** Feed layout mode (G10) — the flat reverse-chron feed, or grouped into
 * per-game sections. A view mode, not a filter (it never narrows the set). */
export type Grouping = "recent" | "game";

export interface Filters {
  q: string;
  game: number | null;
  user: number | null;
  // Selected tags (G9), AND'd — a clip must carry every one to show. Filtered
  // client-side over the already-fetched feed (homelab scale, no pagination),
  // so unlike game/user/date this doesn't hit the server.
  tags: string[];
  dateFrom: string; // yyyy-mm-dd, native <input type="date"> value
  dateTo: string;
}

export const EMPTY_FILTERS: Filters = {
  q: "",
  game: null,
  user: null,
  tags: [],
  dateFrom: "",
  dateTo: "",
};

/** yyyy-mm-dd sorts lexicographically, so a non-empty pair is inverted when From is later than To. */
function dateRangeInverted(from: string, to: string): boolean {
  return from !== "" && to !== "" && from > to;
}

export function filtersAreActive(f: Filters): boolean {
  return (
    f.q !== "" ||
    f.game !== null ||
    f.user !== null ||
    f.tags.length > 0 ||
    f.dateFrom !== "" ||
    f.dateTo !== ""
  );
}

/** A game chip's cover thumb: the cached/fetched grid art, or a deterministic
 * gradient + initials tile when there's no cover (C6b). The <img> GET is what
 * actually triggers the backend's fetch-once-cache — `game.cover` is only a
 * hint, not a gate, so every chip attempts the image regardless of its value. */
function GameChipCover({ game }: { game: Game }) {
  const [broken, setBroken] = useState(false);
  if (broken) {
    return (
      <span className="chip__tile" style={{ background: gameTileGradient(game.name) }}>
        {initials(game.name)}
      </span>
    );
  }
  return (
    <img
      className="chip__cover"
      src={gameCoverUrl(game.id)}
      alt=""
      loading="lazy"
      onError={() => setBroken(true)}
    />
  );
}

/** Tags multi-select (G9) — a trigger with an active-count badge that opens a
 * checkbox panel. Options are the union of tags across the feed (passed in);
 * closes on Escape or an outside click. */
function TagSelect({
  options,
  selected,
  onChange,
}: {
  options: string[];
  selected: string[];
  onChange: (tags: string[]) => void;
}) {
  const [open, setOpen] = useState(false);

  if (options.length === 0) return null;

  const toggle = (tag: string) =>
    onChange(selected.includes(tag) ? selected.filter((t) => t !== tag) : [...selected, tag]);

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger
        className={`tag-trigger${selected.length ? " has" : ""}${open ? " open" : ""}`}
      >
        Tags
        {selected.length > 0 && <span className="tag-trigger__n">{selected.length}</span>}
        <span className="tag-trigger__chev" aria-hidden="true">
          ▾
        </span>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="start" sideOffset={8} className="ui-positioner">
          <Popover.Popup className="tag-panel" aria-label="Filter by tag">
            {options.map((tag) => {
              const on = selected.includes(tag);
              return (
                <Checkbox.Root
                  key={tag}
                  className={`tag-opt${on ? " tag-opt-on" : ""}`}
                  checked={on}
                  onCheckedChange={() => toggle(tag)}
                >
                  <span className="tag-opt__check">
                    <Checkbox.Indicator>
                      <svg
                        width="10"
                        height="10"
                        viewBox="0 0 12 12"
                        aria-hidden="true"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.6"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <path d="M2.2 6.15 4.85 8.8 9.8 3.4" />
                      </svg>
                    </Checkbox.Indicator>
                  </span>
                  {tag}
                </Checkbox.Root>
              );
            })}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

/** The filter bar (§ Filter Chips, R7): search + Recent/By-game toggle, then a
 * labelled row of Game / User chips, a Tags multi-select, and a date range —
 * driving the C6a feed params (tags filter client-side). On phones the controls
 * row collapses behind a Filter button into a Sheet (G12); on desktop it's an
 * always-visible wrapping row.
 */
export default function FilterBar({
  games,
  users,
  allTags,
  value,
  onChange,
  grouping,
  onGroupingChange,
}: {
  games: Game[];
  users: UserOption[];
  allTags: string[];
  value: Filters;
  onChange: (next: Filters) => void;
  grouping: Grouping;
  onGroupingChange: (g: Grouping) => void;
}) {
  const patch = (p: Partial<Filters>) => onChange({ ...value, ...p });
  const active = filtersAreActive(value);
  // Mobile only: the Filter button toggles the controls row into a Sheet.
  // Ignored on desktop, where the row is always shown (CSS).
  const [sheetOpen, setSheetOpen] = useState(false);

  return (
    <div className="filter-bar">
      <div className="filter-bar__top">
        <div className="search">
          <IconSearch />
          <Input
            type="text"
            className="search__input"
            placeholder="Search title, game, or tag…"
            value={value.q}
            onValueChange={(next) => patch({ q: next })}
            aria-label="Search clips"
          />
        </div>

        <button
          type="button"
          className={`filter-btn${sheetOpen ? " open" : ""}`}
          aria-expanded={sheetOpen}
          onClick={() => setSheetOpen((o) => !o)}
        >
          Filter
          {active && <span className="filter-btn__n">on</span>}
          <span className="filter-btn__chev" aria-hidden="true">
            ▾
          </span>
        </button>

        <ToggleGroup
          className="group-toggle"
          aria-label="Feed grouping"
          value={[grouping]}
          onValueChange={(next, details) => {
            if (next.length === 0) {
              details.cancel();
              return;
            }
            onGroupingChange(next[0] as Grouping);
          }}
        >
          <Toggle value="recent" className={grouping === "recent" ? "on" : ""}>
            Recent
          </Toggle>
          <Toggle value="game" className={grouping === "game" ? "on" : ""}>
            By game
          </Toggle>
        </ToggleGroup>
      </div>

      <div className={`filter-controls${sheetOpen ? " is-open" : ""}`}>
        {games.length > 0 && (
          <div className="filter-group">
            <span className="fg-label">Game</span>
            <ToggleGroup
              className="chip-group"
              aria-label="Filter by game"
              value={value.game === null ? [] : [String(value.game)]}
              onValueChange={(next) => patch({ game: next[0] ? Number(next[0]) : null })}
            >
              {games.map((g) => {
                const isActive = value.game === g.id;
                return (
                  <Toggle
                    key={g.id}
                    value={String(g.id)}
                    className={`chip${isActive ? " chip--active" : ""}`}
                  >
                    <GameChipCover game={g} />
                    {g.name}
                  </Toggle>
                );
              })}
            </ToggleGroup>
          </div>
        )}

        {users.length > 0 && (
          <div className="filter-group">
            <span className="fg-label">User</span>
            <ToggleGroup
              className="chip-group"
              aria-label="Filter by user"
              value={value.user === null ? [] : [String(value.user)]}
              onValueChange={(next) => patch({ user: next[0] ? Number(next[0]) : null })}
            >
              {users.map((u) => {
                const isActive = value.user === u.id;
                return (
                  <Toggle
                    key={u.id}
                    value={String(u.id)}
                    className={`chip${isActive ? " chip--active" : ""}`}
                  >
                    {u.name}
                  </Toggle>
                );
              })}
            </ToggleGroup>
          </div>
        )}

        <TagSelect options={allTags} selected={value.tags} onChange={(tags) => patch({ tags })} />

        <div className="date-range">
          <Input
            type="date"
            className="date-range__input"
            aria-label="From date"
            value={value.dateFrom}
            max={value.dateTo || undefined}
            onValueChange={(next, details) => {
              // The native min/max only grays out the calendar. A typed date
              // still commits, so an inverted pair has to be refused here.
              if (dateRangeInverted(next, value.dateTo)) {
                const input = details.event.target;
                if (input instanceof HTMLInputElement) input.value = value.dateFrom;
                return;
              }
              patch({ dateFrom: next });
            }}
          />
          <span className="date-range__sep" aria-hidden="true">
            –
          </span>
          <Input
            type="date"
            className="date-range__input"
            aria-label="To date"
            value={value.dateTo}
            min={value.dateFrom || undefined}
            onValueChange={(next, details) => {
              if (dateRangeInverted(value.dateFrom, next)) {
                const input = details.event.target;
                if (input instanceof HTMLInputElement) input.value = value.dateTo;
                return;
              }
              patch({ dateTo: next });
            }}
          />
        </div>

        {active && (
          <button type="button" className="filters__clear" onClick={() => onChange(EMPTY_FILTERS)}>
            Clear filters
          </button>
        )}
      </div>
    </div>
  );
}
