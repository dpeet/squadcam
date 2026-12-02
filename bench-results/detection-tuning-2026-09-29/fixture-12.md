# 12-clip fixture (Battlefield 6)

The fixed benchmark set for detection tuning, capped at 12 clips by the owner (2026-09-29). Each clip gets the owner's post decision plus the handful of facts a verdict must get right; LLM judges score every model verdict against these. This sheet mirrors [`fixtures.json`](fixtures.json), the source of truth the judge reads; edit both together.

Links open the clip in killfeed. "Prod" is the production verdict as stored today.

| # | Clip | Why it's in the set | Len | Prod said |
|---|---|---|---|---|
| 1 | [297](https://killfeed.example.com/?clip=297) | hard: pickup prompt vs weapon, tank vs IFV | 45 s | post 0.72 |
| 2 | [294](https://killfeed.example.com/?clip=294) | hard: banners without action, no owner kills | 45 s | no 0.45 |
| 3 | [290](https://killfeed.example.com/?clip=290) | hard: fast multi-kill burst | 45 s | post 0.62 |
| 4 | [296](https://killfeed.example.com/?clip=296) | hard: event order across a jump and landing | 45 s | post 0.82 |
| 5 | [292](https://killfeed.example.com/?clip=292) | non-kill highlight: a healing-paddles drag animation | 13 s | post 0.72 |
| 6 | [289](https://killfeed.example.com/?clip=289) | sniper quad kill, then a follow-up headshot kill | 45 s | post 0.93 |
| 7 | [242](https://killfeed.example.com/?clip=242) | jet-to-heli quad kill | 20 s | post 0.92 |
| 8 | [274](https://killfeed.example.com/?clip=274) | owner POSTED it, prod said no: a REDSEC win with a final kill | 20 s | no 0.50 |
| 9 | [160](https://killfeed.example.com/?clip=160) | no-post: a box lands on WolfRunner; funny, not a clear post | 45 s | no 0.85 |
| 10 | [188](https://killfeed.example.com/?clip=188) | really hard post: a win through a bug (dead but not removed) | 45 s | no 0.15 |
| 11 | [277](https://killfeed.example.com/?clip=277) | routine no-post: quick revives, a payback kill, a grenade | 45 s | no 0.30 |
| 12 | [270](https://killfeed.example.com/?clip=270) | non-kill highlight: the game's crazy physics (golf-cart crash) | 20 s | no 0.25 |

## Labels

### 297: post

- Places a mobile respawn, loots at a supply truck (a Long-Range Launcher pickup prompt appears ~4 s; not the weapon used).
- ~40 s scopes an M1A2 SEPv3 (a tank, not an IFV) with the RPG-7V2 and destroys it (kill + VEHICLE DESTROYED ~42 s), Tank Buster badge.

### 294: no post

- Rifle fight; RPG hit on a vehicle (+25 VEHICLE DAMAGE ~20 s); downed by a Traverser; deploy map.
- ~38 s respawns into a UH-79 helicopter that is shot down at once; parachutes as Last Squad Member Alive onto a roof where "Bomb Located" appears. No owner kills; a verdict claiming kills invents them.

### 290: post (clearly)

- Downed, respawns into a Bradley IFV; infantry push in the alleys; objective neutralized.
- The highlight is a burst of **4 kills** in a handful of seconds (owner, 2026-09-29: it looks like 5, but the kill feed proves 4).

### 296: post

- Door gunner in a helicopter; jumps ~38 s, parachutes, lands ~41.6 s.
- On the ground, pulls out the RPG: double kill ~44.1 s, then a triple kill with a vehicle destroyed ~45.1 s. The kills come after landing, not mid-air.

### 292: post

- Non-kill highlight: recorded for a unique animation, a healing-paddles drag. The person is splayed out while dragged with the paddles (visible in the screenshots).

### 289: post

- Sniper quad kill, then a separate follow-up headshot kill after it: 5 kills in total.

### 242: post

- Quad kill from a jet onto a helicopter: the player, flying a jet, blows up a helicopter for four kills (the helicopter is the victim, not the player's aircraft).

### 274: post (POSTED)

- The squad wins a REDSEC (100-player battle royale) match; any REDSEC win is worth posting.
- The player gets a kill at the end, on an easy, stress-free ending, with a high kill score.

### 160: no post

- A box lands on top of WolfRunner, which is the funny moment, but it's not a clear post.

### 188: post (really hard)

- A win through a bug: the player died but the game didn't remove them, so the squad won when the other team died to the fire. Post because it's a bug.

### 277: no post

- Quick revives, a clean payback kill, and a grenade. Routine; probably wouldn't post.

### 270: post

- All about the game's crazy physics (owner confirmed post).
