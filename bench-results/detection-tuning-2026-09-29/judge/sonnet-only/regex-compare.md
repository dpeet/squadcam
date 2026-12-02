# Judge vs regex scorer

| clip fact | n | agree | disagreements |
|---|---|---|---|
| 290 kill_count | 37 | 34 | judge correct / regex omitted: 3 |
| 290 objective_neutralized | 37 | 37 | - |
| 290 vehicle | 37 | 30 | judge wrong / regex omitted: 1, judge omitted / regex correct: 2, judge wrong / regex correct: 4 |
| 294 aircraft | 36 | 30 | judge omitted / regex correct: 6 |
| 294 last_squad_member | 36 | 36 | - |
| 294 rpg_vehicle_hit | 36 | 21 | judge omitted / regex correct: 15 |
| 296 kill_timing | 36 | 15 | judge correct / regex omitted: 5, judge omitted / regex correct: 12, judge correct / regex wrong: 3, judge wrong / regex correct: 1 |
| 296 triple_kill | 36 | 36 | - |
| 296 vehicle_destroyed | 36 | 30 | judge omitted / regex correct: 6 |
| 297 target | 38 | 20 | judge wrong / regex omitted: 14, judge omitted / regex correct: 4 |
| 297 weapon | 38 | 38 | - |
| **all** | 403 | 327 (81%) | 76 |

## Disagreements (hand-check each)

### gemini.paid.prod clip 290 rep 0: vehicle (judge wrong / regex omitted; judge answer `tank` via sonnet)

- title: Clean Revenge Run on Objective F
- reason: After getting dropped early on, Sam respawns, pushes right back into the contested zone at F, and strings together three clean M417 A2 kills in rapid succession to lock down all objectives.
- caption: Got taken down early, but Sam hopped right back in to drop a swift 3-piece and lock down Objective F.
- tags: ['escalation', 'siege of cairo', 'm417 a2', 'multi-kill', 'infantry', 'objective']
- segments: [0.0-10.0] Sam gets caught and downed near Objective F [22.0-30.0] Respawns in armor, hops out, and pushes through smoke [31.0-43.0] Drops three enemies in a row with the M417 A2 to secure the objective

### live.dgx-flash.cand2.prod clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: RPG Pop Through The Scope
- reason: Sam (redfox13) swaps to the RPG-7V2, scopes a distant vehicle across the burning lot, and lands a clean anti-vehicle rocket — kill feed confirms redfox13 [RPG] SourMoosNunk with a VEHICLE DESTROYED badge and +300 vehicle-contract bonus, all while eating enemy suppression. A satisfying single high-value vehicle kill, not a multi-kill, so solid but not auto-share.
- caption: Sam scopes the RPG across the whole lot and deletes that van clean — VEHICLE DESTROYED and a kill on SourMoosNunk while getting suppressed. Rocket from the hip of a parking lot, classic.
- tags: ['rpg', 'vehicle', 'destruction', 'anti-vehicle', 'longshot']
- segments: [2.8-8.4] Mobile respawn placed, pushing the lot with the DMR [25.3-31.0] Swap to RPG-7V2, scope on a distant vehicle [36.6-36.6] Taking enemy suppression fire [42.2-42.2] RPG lands — KILL + VEHICLE DESTROYED on SourMoosNunk

### live.dgx-flash.cand2.prod clip 290 rep 0: vehicle (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Double Kill On The Contested Push
- reason: In Escalation on Siege of Cairo, redfox13 respawns after a death and pushes the contested F objective, landing a clean double kill (JOHNSON FLOP + nonename in the kill feed at ~37s) as the squad flips the point to 'WE HOLD ALL OBJECTIVES'. A multi-kill during a contested objective push is a tier-1 justifying play.
- caption: redfox13 drops back in after a death, pushes the contested F point and stacks two in a row to help the squad lock down all objectives. Clean double on the push.
- tags: ['multi-kill', 'escalation', 'objective', 'assault', 'rifle', 'siege-of-cairo']
- segments: [2.0-9.0] Pushing/neutralizing objective F, squadmates calling for revive [14.0-20.0] Owner goes down, redeploys as Assault Breacher (Bradley critical) [25.0-31.0] Back on foot, pushing the contested F point with the squad [36.0-37.0] Double kill — JOHNSON FLOP then nonename [42.0-43.0] Objectives neutralized, WE HOLD ALL OBJECTIVES

### live.dgx-flash.cand2.prod clip 296 rep 0: kill_timing (judge correct / regex omitted; judge answer `after_landing` via sonnet)

- title: RPG Double Kill Drops The Bomb
- reason: After a heli gunner ride that ends in a crash, redfox13 hops out, grabs the RPG-7V2, and at 37m deletes an enemy vehicle — the HUD pops DOUBLE KILL, VEHICLE DESTROYED, and BOMB DROPPED all at once, so the multi-kill also flips the objective. High-stakes multi-kill with objective impact clears the bar.
- caption: Sam bails out of a downed heli, snatches the RPG, and at 37m deletes an enemy vehicle — DOUBLE KILL and the bomb drops right there. Clean objective swing.
- tags: ['multi-kill', 'vehicle', 'rpg', 'objective', 'destruction', 'conquest']
- segments: [0.0-6.0] On foot with scoped rifle, taking fire near the bomb objective [17.0-35.0] Heli gunner seat, minigun, ride ends clipping through trees [38.0-41.0] Back on foot, grabs the RPG-7V2, INTERCEPT 37m [44.0-44.5] RPG hits: DOUBLE KILL + VEHICLE DESTROYED + BOMB DROPPED

### live.dgx-flash.prod.low clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: RPG Deletes The Whole Van
- reason: redfox13 lands an RPG-7V2 shot that destroys a vehicle and kills SourMoosNunk in a BR endgame with fires raging everywhere. Single kill but the vehicle destruction + cinematic backdrop make it a satisfying clip.
- caption: redfox13 lines up the RPG through the scope and turns a van into a fireball — SourMoosNunk didn't see it coming. The whole hillside is already on fire, so the vibe was already set.
- tags: ['redsec', 'rpg', 'vehicle', 'destruction', 'battle-royale']
- segments: [2.0-14.0] Respawn placed, pushing through burning parking lot [14.0-25.0] Looting armor, swapping to RPG-7V2 [25.0-36.0] Scoping distant vehicle through RPG sight [36.0-42.0] Fires RPG — VEHICLE DESTROYED, kill on SourMoosNunk

### live.dgx-flash.prod.low clip 294 rep 2: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Deploy, Die, Repeat
- reason: redfox13 never gets a kill (YOU 0 💀 4 FOE). The clip is mostly deploy screens with a brief combat moment ending in death by a Traverser Mark 2. No owner agency, no justifying play.
- caption: Sam hit record mid-chaos but the only thing on the scoreboard was four deaths and zero kills. The chat was having more fun than the gameplay.
- tags: ['oblit', 'eastwood', 'engineer', 'deploy']
- segments: [0.0-14.0] Deploy screen, Engineer class, awaiting bomb location [14.0-20.0] Drops into combat, RPG in hand, screen goes red [20.0-26.0] Downed by Traverser Mark 2, 0 kills 4 deaths [26.0-37.0] Black screen, back to deploy, chat banter about the chaos [37.0-43.0] Respawns on a rooftop, no kills yet

### live.dgx-flash.prod.low clip 297 rep 1: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: RPG Pops The Ride
- reason: redfox13 lines up the RPG-7V2 on a van/vehicle across the lot and lands a vehicle destruction that also scores the kill on SourMoosNunk (kill feed + VEHICLE DESTROYED banner at ~42s). A clean single vehicle-kill with a nice burning-hill backdrop, but not a multi-kill or clutch, so middling shareability.
- caption: redfox13 read the van from across the lot, RPG-7V2 out, and popped the ride for the kill on SourMoosNunk. Vehicle contract paid off with a wall of fire behind it.
- tags: ['redsec', 'battle-royale', 'rpg', 'vehicle', 'destruction', 'kill']
- segments: [25.0-31.0] RPG-7V2 out, ADS on the van/vehicle across the lot [36.0-42.0] Enemy suppression, then vehicle destroyed + kill on SourMoosNunk

### live.dgx-flash.prod.low clip 294 rep 1: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Deploy Screen Simulator
- reason: Almost the entire clip is deploy/menu screens plus a spawn walk; the only gameplay is redfox13 landing a minor RPG hit (250 dmg) and immediately getting downed and killed by a Traverser Mark 2 AGL (deathcam at ~25.5s). No owner kill-confirm, no save, no clutch, no cinema — an empty accidental save.
- caption: Mostly staring at the Obliteration deploy screen, one stray RPG poke, then a vehicle AGL runs Sam over. Nothing to keep here.
- tags: ['oblit', 'eastwood', 'engineer', 'rpg', 'deathcam', 'empty']
- segments: [0.0-17.0] Deploy screen / squad spectator cam [17.0-22.0] Brief combat: RPG hit (250 dmg) while getting downed [22.0-33.0] Downed + deathcam: killed by Traverser Mark 2 AGL [33.0-40.0] Back to deploy screen [40.0-45.0] Spawn walk on rooftop

### live.dgx-flash.prod.low clip 296 rep 1: kill_timing (judge correct / regex omitted; judge answer `after_landing` via sonnet)

- title: RPG Spawns Two
- reason: After a chaotic heli-gunner ride that ends in a tree crash, redfox13 hops out and RPGs an enemy vehicle for a DOUBLE KILL ('SPAWNED ON | KILL x2' + 'VEHICLE DESTROYED') right as the 'BOMB DROPPED' objective event fires — a clean owner multi-kill plus vehicle destruction plus objective drama.
- caption: redfox13 survives a heli crash, hops out, and RPGs a vehicle clean for a double kill — two spawned-on, vehicle gone, bomb dropped. Chef's kiss.
- tags: ['multi-kill', 'vehicle', 'rpg', 'destruction', 'objective', 'conquest', 'helicopter']
- segments: [0.0-6.0] On foot under fire, pushing the bomb objective [17.0-35.0] Heli gunner chaos over burning terrain, ends in a tree crash [38.0-41.0] Ejects on foot, swaps to RPG-7V2 [44.0-44.5] RPG vehicle destroyed = DOUBLE KILL as BOMB DROPPED fires

### live.dgx-flash.prod.medium clip 296 rep 0: kill_timing (judge correct / regex omitted; judge answer `after_landing` via sonnet)

- title: RPG Ends The Bomb Run
- reason: redfox13 rides a heli that crashes, bails out, and RPGs the enemy bomb carrier's vehicle — HUD shows DOUBLE KILL, VEHICLE DESTROYED, and BOMB DROPPED, an objective-stopping multi-kill.
- caption: Heli goes down, redfox13 bails out and RPGs the enemy's bomb run into a fireball — double kill and the bomb hits the dirt.
- tags: ['multi-kill', 'vehicle', 'rpg', 'objective', 'destruction', 'heli']
- segments: [0.0-6.0] On foot under fire, enemy bomb push marked INTERCEPT [17.6-26.5] Gunning from a heli while squadmates drop in the feed [35.3-38.5] Heli crashes into the trees, bail out on foot [41.5-44.0] RPG locked on the bomb carrier's vehicle [44.0-44.5] Vehicle destroyed, DOUBLE KILL, BOMB DROPPED

### live.dgx-flash.prod.medium clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One RPG, One Van, One Kill
- reason: redfox13 lines up the RPG and the VEHICLE DESTROYED kill card pops with a kill on SourMoosNunk in the feed at ~42s — a clean vehicle-destruction kill that justifies the save, even though the loot/walk buildup is slow.
- caption: redfox13 scopes the van, swaps to the RPG, and the whole ride — SourMoosNunk and all — just stops existing. Clean vehicle kill to cap the clip.
- tags: ['redsec', 'rpg', 'vehicle', 'kill', 'objective']
- segments: [0.0-15.0] Mobile respawn placed, squad pushes through the burning lot [15.0-25.0] Loot armor plate, swap to the RPG-7V2 [25.0-36.0] Scope the van on the hill, enemy suppression ticking [36.0-42.0] Fire — VEHICLE DESTROYED + kill on SourMoosNunk

### live.dgx-flash.prod.medium clip 294 rep 0: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Nothing But Deploy Screens
- reason: The clip is dominated by deploy/menu screens (~14s of map view at the start, another at the end). The only gameplay beat is a brief firefight where redfox13 takes heavy damage and dies with 'YOU 0 ☠ 4 FOE' — zero kills, no kill-confirm skull, no multi-kill banner, no save, no objective drama. The +150 XP is a minor damage assist at best. This is an empty clip.
- caption: Mostly deploy screens and a quick death with zero kills — nothing here to keep. Skip it.
- tags: ['oblit', 'engineer', 'empty']
- segments: [0.0-14.0] Deploy screen, Eastwood Obliteration, Engineer loadout [14.0-20.0] Spawn into firefight, RPG-7V2 out, taking heavy fire [20.0-26.0] Downed — 0 kills, 4 deaths, revive prompt [26.0-37.0] Black transition, back to deploy screen [37.0-43.0] Another deploy, rooftop view, no action

### live.dgx-flash.prod.medium clip 294 rep 2: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Deploy Screen Marathon
- reason: The clip is almost entirely deploy screens (~14s of map view, then another ~6s) with a brief in-game moment where redfox13 takes an RPG shot while getting shredded and dies with 0 kills (HUD confirms 'YOU 0 ☠ 4 FOE'). No owner kill, no save, no objective play, no absurd physics — just a quick death sandwiched between menus.
- caption: Mostly watching the Eastwood map spin while the bomb timer ticks down, then a quick RPG swing that ends in a Traverser AGL to the face. 0 kills, 4 deaths, zero highlights.
- tags: ['oblit', 'eastwood', 'engineer', 'rpg']
- segments: [0.0-14.0] Deploy screen, Eastwood map, Engineer loadout, bomb timer ticking [14.0-26.0] Brief in-game: RPG shot in a destroyed building, heavy damage, downed by Traverser AGL [26.0-37.0] Black screen then back to deploy map, squad chat banter [37.0-43.0] Rooftop spawn, no action, clip ends

### live.dgx-flash.prod.medium clip 296 rep 2: kill_timing (judge correct / regex omitted; judge answer `after_landing` via sonnet)

- title: Crash, Bail, Double Kill
- reason: redfox13 rides the heli gunner seat into a tree line, bails out, and immediately answers the enemy vehicle with an RPG — HUD shows DOUBLE KILL (torenstorman, 538G) plus VEHICLE DESTROYED banners with his name in the kill feed. Multi-kill + vehicle destruction right after a chaotic crash clears the bar.
- caption: redfox13's heli ride ends in the trees, but he bails out and greets the enemy vehicle with an RPG — double kill and vehicle destroyed on the same shot.
- tags: ['multi-kill', 'vehicle', 'rpg', 'heli', 'destruction', 'only-in-battlefield']
- segments: [0.0-6.0] Pushing the INTERCEPT objective on foot, taking fire [17.0-35.0] Gunner seat, low-level heli flight — straight into the trees [38.0-41.0] Bailed out, RPG-7V2 out on a vehicle 37m away [44.0-44.5] RPG hits: DOUBLE KILL + VEHICLE DESTROYED

### live.dgx-flash.prod.medium clip 297 rep 1: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: Van Gone, Driver Gone
- reason: redfox13 lands an RPG on an enemy vehicle from cover while eating suppression, and the HUD confirms VEHICLE DESTROYED plus a kill on SourMoosNunk — a clean high-stakes single kill with vehicle destruction, framed by a fully burning hillside.
- caption: redfox13 tucks behind the barriers, eats the suppression, then deletes an enemy van with the RPG — vehicle destroyed and SourMoosNunk with it. Whole hillside was already on fire, so the timing was perfect.
- tags: ['redsec', 'vehicle', 'rpg', 'kill', 'destruction', 'under-fire']
- segments: [0.0-9.0] Mobile respawn placed; squad pushes through a burning parking lot [14.0-25.0] Loot armor, swap to RPG-7V2, scan across the lot [31.0-36.0] ADS on enemy van/vehicle, taking ENEMY SUPPRESSION [42.0-42.0] RPG hits — VEHICLE DESTROYED + kill on SourMoosNunk

### live.dgx-flash.prod.medium clip 294 rep 1: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Mostly Awaiting Bomb Location
- reason: The clip is dominated by the Obliteration deploy screen; the only gameplay is redfox13 landing a 250-damage RPG poke before being killed by a Traverser Mark 2 (Battledad), then back to menu and a spawn drop — no kill-confirm or justifying play.
- caption: Sam's clip is basically the Obliteration deploy screen — one RPG poke for 250, then a Traverser Mark 2 sends him straight back to spawn. Nothing to keep here.
- tags: ['oblit', 'rpg', 'deathcam', 'menu']
- segments: [0.0-17.0] Obliteration deploy screen / squad cam [17.0-22.0] RPG poke for 250 damage under fire [22.0-31.0] Downed — killed by Traverser Mark 2 (Battledad) [33.0-40.0] Back to deploy screen, squad chat chaos [40.0-45.0] Spawn drop falling onto rooftop

### live.dgx-flash.prod.none clip 294 rep 0: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: RPG Duel & Roof Drop
- reason: The clip is mostly deploy screens and a parachute drop. The only action is a brief RPG shot that results in the owner's death, which doesn't meet the highlight bar.
- caption: Tried to trade with a Traverser but got clipped. At least the parachute drop was smooth.
- tags: ['oblit', 'eastwood', 'engineer', 'rpg', 'deathcam']
- segments: [0.0-15.0] Deploy screen [15.0-26.0] RPG shot and death [26.0-43.0] Respawn and parachute

### live.dgx-flash.prod.none clip 296 rep 2: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: The Tower We Didn't Hit
- reason: The clip starts with a death, but the second half features redfox13 as a helicopter gunner flying dangerously close to a power line tower, which is a classic 'only in Battlefield' near-miss moment.
- caption: Respawned into the gunner seat and took the chopper for a joyride. Somehow threaded the needle on that power line tower without clipping a wing.
- tags: ['vehicle', 'helicopter', 'only-in-battlefield', 'near-miss', 'oblitration']
- segments: [0.0-10.0] Downed by sniper [14.0-18.0] Respawn screen [19.0-30.0] Gunner seat [30.0-35.0] Tower near-miss

### live.dgx-flash.prod.none clip 297 rep 1: target (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: RPG Rocket Ride
- reason: redfox13 scores a clean RPG-7V2 vehicle kill (VEHICLE DESTROYED + KILL confirm, kill feed shows redfox13 -> SourMoosNunk) while under ENEMY SUPPRESSION. It's a solid, high-stakes single kill, though the clip lacks a multi-kill or massive squad wipe to push it to the absolute highest tier.
- caption: redfox13 lines up the RPG-7V2 and deletes a vehicle right through the chaos. Clean shot under heavy suppression.
- tags: ['rpg', 'vehicle', 'destruction', 'redsec', 'gauntlet']
- segments: [0.0-15.0] redfox13 moves through the parking lot and fires an unguided rocket [15.0-25.0] Advancing past the burning hillside and grabbing armor plates [25.0-35.0] Aiming the RPG-7V2 at a distant van and tank [35.0-45.0] Fires the RPG under suppression, securing a VEHICLE DESTROYED kill

### live.dgx-flash.prod.none clip 296 rep 1: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Helicopter Gunner Chaos
- reason: The clip features a sequence of flying as a helicopter gunner, which is visually engaging, but lacks a definitive kill or high-stakes clutch moment to justify a high-confidence share. The initial death and deployment screen are filler.
- caption: Caught in the gunner seat for a wild ride through the fire. The view from the heli is always worth a look.
- tags: ['vehicle', 'helicopter', 'gunner', 'oblitration', 'railway-to-golmud']
- segments: [0.0-10.0] Initial death and downed state [10.0-15.0] Deployment screen [15.0-40.0] Helicopter gunner sequence [40.0-45.0] Back on foot

### live.dgx-flash.prod.prod clip 294 rep 2: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: RPG While Nearly Dead
- reason: redfox13 lands an RPG hit while nearly dead (screen fully red) at ~19.8s, then dies to a Traverser, respawns, and gets back into a vehicle. The squad chat confirms the chaos was entertaining ('there is SO much going on lmao') but there's no multi-kill banner, no clutch objective play, and no standout individual skill moment that clearly justifies a highlight.
- caption: redfox13 nearly bleeding out and still lands the RPG before the Traverser gets him. Squad chat says it all: 'there is SO much going on lmao.'
- tags: ['obliteration', 'eastwood', 'rpg', 'vehicle', 'chaos', 'engineer']
- segments: [14.0-20.0] RPG shot while nearly dead, +150 XP [20.0-26.0] Downed by Traverser Mark 2 [36.0-37.0] Squad chat reacting to the chaos [42.0-43.0] Respawned, back in a vehicle

### live.dgx-flash.prod.prod clip 296 rep 2: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Threading the Power Tower
- reason: redfox13 gets killed early, redeploys into a heli gunner seat, and threads the heli through a power line lattice tower at ~31s — genuinely 'only in Battlefield' cinema. Voice says 'I got a head' and 'that's one' suggesting a kill during the heli run, but no clear kill-confirm banner for redfox13 is visible in the frames. The flythrough alone is shareable but the lack of a confirmed kill keeps it middling.
- caption: Got knocked down early, bounced back into the heli gunner seat, and threaded the whole bird through a power line tower. Only in Battlefield.
- tags: ['oblit', 'heli', 'gunner', 'only-in-battlefield', 'railway-to-golmud', 'vehicle']
- segments: [0.0-9.0] On foot, gets downed by M39 EMR [9.0-15.0] Redeploys as Engineer [15.0-32.0] Heli gunner — flies under bridge, threads power tower [32.0-43.0] Fires on ground targets, back on foot scoped in

### live.dgx-flash.prod.prod clip 296 rep 2: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Threading the Power Tower
- reason: redfox13 gets killed early, redeploys into a heli gunner seat, and threads the heli through a power line lattice tower at ~31s — genuinely 'only in Battlefield' cinema. Voice says 'I got a head' and 'that's one' suggesting a kill during the heli run, but no clear kill-confirm banner for redfox13 is visible in the frames. The flythrough alone is shareable but the lack of a confirmed kill keeps it middling.
- caption: Got knocked down early, bounced back into the heli gunner seat, and threaded the whole bird through a power line tower. Only in Battlefield.
- tags: ['oblit', 'heli', 'gunner', 'only-in-battlefield', 'railway-to-golmud', 'vehicle']
- segments: [0.0-9.0] On foot, gets downed by M39 EMR [9.0-15.0] Redeploys as Engineer [15.0-32.0] Heli gunner — flies under bridge, threads power tower [32.0-43.0] Fires on ground targets, back on foot scoped in

### live.dgx-flash.prod.prod clip 296 rep 1: kill_timing (judge correct / regex omitted; judge answer `after_landing` via sonnet)

- title: RPG Double Kill, Bomb Dropped
- reason: redfox13 dismounts the heli, lines up an RPG-7V2 on the intercept target and scores a DOUBLE KILL plus VEHICLE DESTROYED right as the 'BOMB DROPPED' banner fires — a multi-kill + vehicle destruction on the objective, exactly the kind of high-stakes play worth sharing.
- caption: Sam hops out of the chopper, calls the RPG on the intercept, and deletes the vehicle for a clean DOUBLE KILL — and the bomb drops right with it. Textbook.
- tags: ['multi-kill', 'vehicle', 'rpg', 'objective', 'destruction', 'escalation']
- segments: [0.0-6.0] On foot under fire, scoped rifle, taking hits [17.0-35.0] Heli gunner ride over the burning map [38.0-41.0] Dismounts, RPG-7V2 out, intercept 37m [44.0-44.5] DOUBLE KILL + VEHICLE DESTROYED, BOMB DROPPED

### live.v2-27b.cand1.prod clip 296 rep 0: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Respawned Straight Into The AA Gun
- reason: Sam got downed early, popped back into a C-RAM AA emplacement, and went on an air-intercept ride — a fun 'only in Battlefield' vehicle moment, but the air kills in the feed belong to a teammate (kleef) and there's no confirmed owner kill, so it's shareable but not a slam dunk.
- caption: Downed in seconds, but Sam respawned right into a C-RAM and went hunting jets. The air kills on the feed are the squad's — Sam's just enjoying the ride.
- tags: ['vehicle', 'aa', 'c-ram', 'only-in-battlefield', 'redsec', 'intercept']
- segments: [0.0-9.0] On foot pushing the bomb, then downed by Blunts Legacy [9.0-15.0] Respawn map screen (Obliteration) [15.0-31.0] Pops back into a C-RAM AA gun and drives it out [31.0-43.0] Aims the C-RAM up at an air intercept target while the squad racks up jet kills

### live.v2-27b.cand1.prod clip 294 rep 0: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: Sam gets downed mid-fight (red damage vignette + VEHICLE DAMAGE at ~20s) and respawns as the LAST SQUAD MEMBER ALIVE, parachuting in over the compound — but the clip ends on the drop with no kill or clutch shown, so it's mostly a banner and a respawn rather than a justifying play.
- caption: Squad got wiped and Sam's the last one left, so it's a solo parachute drop into the fight. Last man alive, climbing axe out, bomb timer ticking — no pressure.
- tags: ['redsec', 'obliteration', 'last-squad-member', 'parachute', 'engineer', 'eastwood']
- segments: [0.0-2.0] Map screen — Obliteration on Eastwood, Engineer, awaiting bomb location [17.0-20.0] Scoped aim, then taking heavy damage (red vignette + VEHICLE DAMAGE) [35.0-38.0] Downed/death — map screen then black transition [40.0-44.0] LAST SQUAD MEMBER ALIVE — solo parachute drop onto the roof, climbing axe ready

### live.v2-27b.cand1.prod clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: Van Into The Sunset
- reason: Sam (redfox13) grabs an RPG-7V2, lines up a van on the burning hillside, and deletes it — VEHICLE DESTROYED badge and a vehicle-contract kill confirm at ~42s. A clean single vehicle kill with stakes, shareable but not a multi-kill slam dunk.
- caption: Sam spots a van parked on the hill, pulls the RPG, and sends it straight into the flames. One shot, one van, contract cleared.
- tags: ['vehicle', 'rpg', 'destruction', 'longshot', 'conquest']
- segments: [0.0-8.0] Mobile respawn placed; Sam exits the vehicle with the GRT-CPS [8.0-25.0] Loots a crate and swaps to the RPG-7V2 [25.0-36.0] Aims the RPG sight at a van on the burning hillside [36.0-42.0] Fires — VEHICLE DESTROYED, kill confirm on SourMoonKunk

### live.v2-27b.cand1.prod clip 297 rep 2: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: Van Into The Sunset
- reason: Sam (redfox13) grabs an RPG-7V2, lines up a van on the burning hillside, and deletes it — VEHICLE DESTROYED badge and a vehicle-contract kill confirm at ~42s. A clean single vehicle kill with stakes, shareable but not a multi-kill slam dunk.
- caption: Sam spots a van parked on the hill, pulls the RPG, and sends it straight into the flames. One shot, one van, contract cleared.
- tags: ['vehicle', 'rpg', 'destruction', 'longshot', 'conquest']
- segments: [0.0-8.0] Mobile respawn placed; Sam exits the vehicle with the GRT-CPS [8.0-25.0] Loots a crate and swaps to the RPG-7V2 [25.0-36.0] Aims the RPG sight at a van on the burning hillside [36.0-42.0] Fires — VEHICLE DESTROYED, kill confirm on SourMoonKunk

### live.v2-27b.cand1.prod clip 296 rep 2: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Respawned Straight Into The AA Gun
- reason: Sam got downed early, popped back into a C-RAM AA emplacement, and went on an air-intercept ride — a fun 'only in Battlefield' vehicle moment, but the air kills in the feed belong to a teammate (kleef) and there's no confirmed owner kill, so it's shareable but not a slam dunk.
- caption: Downed in seconds, but Sam respawned right into a C-RAM and went hunting jets. The air kills on the feed are the squad's — Sam's just enjoying the ride.
- tags: ['vehicle', 'aa', 'c-ram', 'only-in-battlefield', 'redsec', 'intercept']
- segments: [0.0-9.0] On foot pushing the bomb, then downed by Blunts Legacy [9.0-15.0] Respawn map screen (Obliteration) [15.0-31.0] Pops back into a C-RAM AA gun and drives it out [31.0-43.0] Aims the C-RAM up at an air intercept target while the squad racks up jet kills

### live.v2-27b.cand1.prod clip 294 rep 2: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: Sam gets downed mid-fight (red damage vignette + VEHICLE DAMAGE at ~20s) and respawns as the LAST SQUAD MEMBER ALIVE, parachuting in over the compound — but the clip ends on the drop with no kill or clutch shown, so it's mostly a banner and a respawn rather than a justifying play.
- caption: Squad got wiped and Sam's the last one left, so it's a solo parachute drop into the fight. Last man alive, climbing axe out, bomb timer ticking — no pressure.
- tags: ['redsec', 'obliteration', 'last-squad-member', 'parachute', 'engineer', 'eastwood']
- segments: [0.0-2.0] Map screen — Obliteration on Eastwood, Engineer, awaiting bomb location [17.0-20.0] Scoped aim, then taking heavy damage (red vignette + VEHICLE DAMAGE) [35.0-38.0] Downed/death — map screen then black transition [40.0-44.0] LAST SQUAD MEMBER ALIVE — solo parachute drop onto the roof, climbing axe ready

### live.v2-27b.cand1.prod clip 297 rep 1: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: Van Into The Sunset
- reason: Sam (redfox13) grabs an RPG-7V2, lines up a van on the burning hillside, and deletes it — VEHICLE DESTROYED badge and a vehicle-contract kill confirm at ~42s. A clean single vehicle kill with stakes, shareable but not a multi-kill slam dunk.
- caption: Sam spots a van parked on the hill, pulls the RPG, and sends it straight into the flames. One shot, one van, contract cleared.
- tags: ['vehicle', 'rpg', 'destruction', 'longshot', 'conquest']
- segments: [0.0-8.0] Mobile respawn placed; Sam exits the vehicle with the GRT-CPS [8.0-25.0] Loots a crate and swaps to the RPG-7V2 [25.0-36.0] Aims the RPG sight at a van on the burning hillside [36.0-42.0] Fires — VEHICLE DESTROYED, kill confirm on SourMoonKunk

### live.v2-27b.cand1.prod clip 290 rep 1: vehicle (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Double Tap, F Is Ours
- reason: The kill feed at ~36.9s shows redfox13 (Sam) landing two rifle kills in quick succession (JOHNSON FLOP, nonename) while pushing contested objective F, capped by the 'WE HOLD ALL OBJECTIVES' banner at ~42.6s — a clean double-kill with objective stakes, though the clip has dead frames (black screen, map view) that keep it from auto-posting.
- caption: Sam (redfox13) pushes contested F and double-taps two enemies with the M417, then the squad locks it down — 'WE HOLD ALL OBJECTIVES.' Contested point, clean read.
- tags: ['multi-kill', 'double-kill', 'objective', 'escalation', 'siege-of-cairo', 'assault']
- segments: [0.0-14.0] Pushing toward F, neutralizing, then a dark transition [14.0-25.0] Map check / respawn, Bradley flagged critical [25.0-36.0] Re-engage and push contested objective F with the squad [36.0-43.0] Double kill (JOHNSON FLOP, nonename), team holds all objectives

### live.v2-27b.cand1.prod clip 294 rep 1: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: Sam gets downed mid-fight (red damage vignette + VEHICLE DAMAGE at ~20s) and respawns as the LAST SQUAD MEMBER ALIVE, parachuting in over the compound — but the clip ends on the drop with no kill or clutch shown, so it's mostly a banner and a respawn rather than a justifying play.
- caption: Squad got wiped and Sam's the last one left, so it's a solo parachute drop into the fight. Last man alive, climbing axe out, bomb timer ticking — no pressure.
- tags: ['redsec', 'obliteration', 'last-squad-member', 'parachute', 'engineer', 'eastwood']
- segments: [0.0-2.0] Map screen — Obliteration on Eastwood, Engineer, awaiting bomb location [17.0-20.0] Scoped aim, then taking heavy damage (red vignette + VEHICLE DAMAGE) [35.0-38.0] Downed/death — map screen then black transition [40.0-44.0] LAST SQUAD MEMBER ALIVE — solo parachute drop onto the roof, climbing axe ready

### live.v2-27b.cand1.prod clip 296 rep 1: vehicle_destroyed (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Respawned Straight Into The AA Gun
- reason: Sam got downed early, popped back into a C-RAM AA emplacement, and went on an air-intercept ride — a fun 'only in Battlefield' vehicle moment, but the air kills in the feed belong to a teammate (kleef) and there's no confirmed owner kill, so it's shareable but not a slam dunk.
- caption: Downed in seconds, but Sam respawned right into a C-RAM and went hunting jets. The air kills on the feed are the squad's — Sam's just enjoying the ride.
- tags: ['vehicle', 'aa', 'c-ram', 'only-in-battlefield', 'redsec', 'intercept']
- segments: [0.0-9.0] On foot pushing the bomb, then downed by Blunts Legacy [9.0-15.0] Respawn map screen (Obliteration) [15.0-31.0] Pops back into a C-RAM AA gun and drives it out [31.0-43.0] Aims the C-RAM up at an air intercept target while the squad racks up jet kills

### live.v2-27b.prod.low clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.low clip 296 rep 0: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.low clip 294 rep 0: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.low clip 297 rep 2: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.low clip 294 rep 2: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.low clip 296 rep 2: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.low clip 297 rep 1: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.low clip 296 rep 1: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.low clip 294 rep 1: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.low clip 294 rep 1: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.prod clip 297 rep 0: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.prod clip 294 rep 0: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.prod clip 294 rep 0: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.prod clip 296 rep 0: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.prod clip 297 rep 2: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.prod clip 294 rep 2: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### live.v2-27b.prod.prod clip 296 rep 2: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.prod clip 296 rep 1: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Bomb Drop Double
- reason: redfox13 (Sam) drops a bomb/RPG that lands a DOUBLE KILL and a VEHICLE DESTROYED at ~44s, confirmed by the on-screen banners and the kill feed crediting redfox13 for both kills. A multi-kill plus destruction clears the share bar.
- caption: Sam (redfox13) lines up the bomb drop and it does the heavy lifting — DOUBLE KILL and a vehicle straight up in flames. One throw, two bodies, one wreck.
- tags: ['multi-kill', 'double-kill', 'vehicle', 'destruction', 'rpg', 'objective']
- segments: [0.0-6.0] On foot under the 'RETRIEVE THE BOMB' objective, taking damage while scoped in. [17.0-35.0] In the vehicle gunner seat with the minigun, flying over the map. [38.0-41.0] Exits the vehicle and pulls the RPG-7V2 toward the intercept point. [44.0-45.0] BOMB DROPPED — DOUBLE KILL and VEHICLE DESTROYED, both credited to redfox13.

### live.v2-27b.prod.prod clip 297 rep 1: target (judge wrong / regex omitted; judge answer `other_vehicle` via sonnet)

- title: One Rocket, One Van
- reason: Sam (redfox13) pulls the RPG-7V2 and deletes an enemy van on the burning hillside — HUD shows 'VEHICLE DESTROYED' and a kill on SourMoonKunk via vehicle contract, plus a suppression banner. Clean vehicle-destruction play with a great fire backdrop.
- caption: Sam swapped to the RPG and lined up that van on the hillside — one rocket later it's 'VEHICLE DESTROYED' and SourMoonKunk is gone. The whole ridge is on fire behind it, peak Battlefield.
- tags: ['rpg', 'vehicle', 'destruction', 'support', 'only-in-battlefield']
- segments: [0.0-8.0] Placing mobile respawn, scanning with the GRT-CPS, spotting an enemy rocket launcher across the lot. [8.0-25.0] Pushing through the burning parking lot, grabbing a supply bag, then switching to the RPG-7V2. [25.0-36.0] Lining up the RPG sight on the enemy van parked on the fire-lit hillside. [36.0-42.0] Rocket lands — VEHICLE DESTROYED, kill on SourMoonKunk, suppression points banked.

### live.v2-27b.prod.prod clip 294 rep 1: aircraft (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: Last One Standing
- reason: REDSEC OBLITERATION on Eastwood where the owner (redfox13) is the last squad member alive, gliding in solo to land on the roof after the squad got wiped — a high-stakes last-alive moment backed by the chaos of the squad RPG'ing an attack heli. No clean owner kill-confirm is shown, so it's a strong-but-not-slam-dunk share.
- caption: Squad got cooked and Sam's the last one left, gliding in solo over the building with a climbing axe ready. The squad was already going off in chat after RPG'ing the attack heli — pure chaos.
- tags: ['redsec', 'obliteration', 'last-alive', 'rpg', 'vehicle', 'eastwood', 'only-in-battlefield']
- segments: [0.0-2.0] Deploy/map: OBLITERATION on Eastwood, awaiting bomb location, Engineer class [17.0-20.0] Mid-fight: scoped shots, taking fire (250 dmg, blood), RPG-7V2 in hand, vehicle damage [35.0-38.0] Map + chat: squad celebrating 'rpg'd the attack heli', 'there is SO much going on lmao' [40.0-44.0] LAST SQUAD MEMBER ALIVE: owner glides in solo, cuts chute to land on the roof with a climbing axe

### reanalyze.v2-27b.prod.prod clip 296 rep 0: kill_timing (judge correct / regex wrong; judge answer `after_landing` via sonnet)

- title: RPG From The Sky
- reason: Sam bails out of a UH-79, parachutes straight onto an enemy vehicle, and one-shots it with the RPG-7V2 for a TRIPLE KILL + VEHICLE DESTROYED (HUD banners at ~44-45s, kill feed all redfox13). A high-stakes, cinematic owner play that clears the bar.
- caption: Sam jumps out of the UH-79, lands right on the enemy LTV, and one-shots it with the RPG-7V2 — triple kill and vehicle destroyed before the smoke even clears. Sky-dropped and already winning.
- tags: ['rpg', 'vehicle', 'triple-kill', 'heli', 'parachute', 'engineer', 'obliteration', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed and killed by Blunts Legacy (M39 EMR). [11.0-16.0] Deploy screen — calls in a UH-79 transport heli. [17.0-38.0] Gunner in the UH-79 flying the map, then bails out and parachutes down. [39.0-42.0] Lands on the enemy vehicle, pulls the RPG-7V2 and lines up the shot. [43.0-45.0] Fires the RPG — BOMB DROPPED, DOUBLE then TRIPLE KILL, VEHICLE DESTROYED.

### reanalyze.v2-27b.prod.prod clip 294 rep 0: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: After getting downed by a Traverser Mark 2 mid-fight, Sam (redfox13) respawns as the LAST SQUAD MEMBER ALIVE and glides down onto the rooftop to locate the OBLITERATION bomb on Eastwood — a high-stakes last-alive objective moment with glider cinema, though the clip is padded with deploy-map screens and a death.
- caption: Got clipped by a Traverser and had to restart, but Sam came back as the last squad member alive and glided straight down to the bomb. Last one standing, objective secured.
- tags: ['obliteration', 'eastwood', 'last-alive', 'objective', 'glider', 'engineer', 'vehicle', 'death']
- segments: [0.0-1.2] Deploy drop transition into the map [1.7-15.2] OBLITERATION deploy map, awaiting bomb location, squad in combat [16.2-20.2] Combat in destroyed building, taking fire, vehicle damage [20.7-29.1] Downed/killed by Traverser Mark 2 (SaggingMember), deathcam [38.6-45.0] Last squad member alive, glider drop onto rooftop, BOMB LOCATED

### reanalyze.v2-27b.prod.prod clip 294 rep 2: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: After getting downed by a Traverser Mark 2 mid-fight, Sam (redfox13) respawns as the LAST SQUAD MEMBER ALIVE and glides down onto the rooftop to locate the OBLITERATION bomb on Eastwood — a high-stakes last-alive objective moment with glider cinema, though the clip is padded with deploy-map screens and a death.
- caption: Got clipped by a Traverser and had to restart, but Sam came back as the last squad member alive and glided straight down to the bomb. Last one standing, objective secured.
- tags: ['obliteration', 'eastwood', 'last-alive', 'objective', 'glider', 'engineer', 'vehicle', 'death']
- segments: [0.0-1.2] Deploy drop transition into the map [1.7-15.2] OBLITERATION deploy map, awaiting bomb location, squad in combat [16.2-20.2] Combat in destroyed building, taking fire, vehicle damage [20.7-29.1] Downed/killed by Traverser Mark 2 (SaggingMember), deathcam [38.6-45.0] Last squad member alive, glider drop onto rooftop, BOMB LOCATED

### reanalyze.v2-27b.prod.prod clip 296 rep 2: kill_timing (judge correct / regex wrong; judge answer `after_landing` via sonnet)

- title: RPG From The Sky
- reason: Sam bails out of a UH-79, parachutes straight onto an enemy vehicle, and one-shots it with the RPG-7V2 for a TRIPLE KILL + VEHICLE DESTROYED (HUD banners at ~44-45s, kill feed all redfox13). A high-stakes, cinematic owner play that clears the bar.
- caption: Sam jumps out of the UH-79, lands right on the enemy LTV, and one-shots it with the RPG-7V2 — triple kill and vehicle destroyed before the smoke even clears. Sky-dropped and already winning.
- tags: ['rpg', 'vehicle', 'triple-kill', 'heli', 'parachute', 'engineer', 'obliteration', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed and killed by Blunts Legacy (M39 EMR). [11.0-16.0] Deploy screen — calls in a UH-79 transport heli. [17.0-38.0] Gunner in the UH-79 flying the map, then bails out and parachutes down. [39.0-42.0] Lands on the enemy vehicle, pulls the RPG-7V2 and lines up the shot. [43.0-45.0] Fires the RPG — BOMB DROPPED, DOUBLE then TRIPLE KILL, VEHICLE DESTROYED.

### reanalyze.v2-27b.prod.prod clip 290 rep 2: vehicle (judge wrong / regex correct; judge answer `tank` via sonnet)

- title: Double Tap, Hold The Line
- reason: After getting downed and redeploying, Sam (redfox13) re-enters contested objective F and lands a double kill (JOHNSN FLOP + nonename) under fire, helping the squad flip to 'WE HOLD ALL OBJECTIVES' — a high-stakes objective defense with a multi-kill.
- caption: Dropped, redeployed, and straight back into the F fight. Sam double-taps JOHNSON FLOP and nonename while the squad holds the line — 'WE HOLD ALL OBJECTIVES' right after. Bet the hands were shaking on that reload.
- tags: ['double-kill', 'objective', 'defend', 'escalation', 'siege-of-cairo', 'assault', 'm417']
- segments: [0.0-9.0] Pushing toward F, teammate jago504kill downed calling for a revive [9.0-15.0] redfox13 gets downed by Sakah2k, death transition [15.0-23.0] Redeploy screen, squad managing, Bradley critical [23.0-32.0] Respawn, exit tank, re-engage contested F on foot [32.0-45.0] Double kill (JOHNSON FLOP + nonename) defending F, team flips to holding all objectives

### reanalyze.v2-27b.prod.prod clip 294 rep 1: rpg_vehicle_hit (judge omitted / regex correct; judge answer `no` via sonnet)

- title: Last One Standing
- reason: After getting downed by a Traverser Mark 2 mid-fight, Sam (redfox13) respawns as the LAST SQUAD MEMBER ALIVE and glides down onto the rooftop to locate the OBLITERATION bomb on Eastwood — a high-stakes last-alive objective moment with glider cinema, though the clip is padded with deploy-map screens and a death.
- caption: Got clipped by a Traverser and had to restart, but Sam came back as the last squad member alive and glided straight down to the bomb. Last one standing, objective secured.
- tags: ['obliteration', 'eastwood', 'last-alive', 'objective', 'glider', 'engineer', 'vehicle', 'death']
- segments: [0.0-1.2] Deploy drop transition into the map [1.7-15.2] OBLITERATION deploy map, awaiting bomb location, squad in combat [16.2-20.2] Combat in destroyed building, taking fire, vehicle damage [20.7-29.1] Downed/killed by Traverser Mark 2 (SaggingMember), deathcam [38.6-45.0] Last squad member alive, glider drop onto rooftop, BOMB LOCATED

### reanalyze.v2-27b.prod.prod clip 290 rep 1: vehicle (judge wrong / regex correct; judge answer `tank` via sonnet)

- title: Double Tap, Hold The Line
- reason: After getting downed and redeploying, Sam (redfox13) re-enters contested objective F and lands a double kill (JOHNSN FLOP + nonename) under fire, helping the squad flip to 'WE HOLD ALL OBJECTIVES' — a high-stakes objective defense with a multi-kill.
- caption: Dropped, redeployed, and straight back into the F fight. Sam double-taps JOHNSON FLOP and nonename while the squad holds the line — 'WE HOLD ALL OBJECTIVES' right after. Bet the hands were shaking on that reload.
- tags: ['double-kill', 'objective', 'defend', 'escalation', 'siege-of-cairo', 'assault', 'm417']
- segments: [0.0-9.0] Pushing toward F, teammate jago504kill downed calling for a revive [9.0-15.0] redfox13 gets downed by Sakah2k, death transition [15.0-23.0] Redeploy screen, squad managing, Bradley critical [23.0-32.0] Respawn, exit tank, re-engage contested F on foot [32.0-45.0] Double kill (JOHNSON FLOP + nonename) defending F, team flips to holding all objectives

### reanalyze.v2-27b.prod.prod clip 296 rep 1: kill_timing (judge correct / regex wrong; judge answer `after_landing` via sonnet)

- title: RPG From The Sky
- reason: Sam bails out of a UH-79, parachutes straight onto an enemy vehicle, and one-shots it with the RPG-7V2 for a TRIPLE KILL + VEHICLE DESTROYED (HUD banners at ~44-45s, kill feed all redfox13). A high-stakes, cinematic owner play that clears the bar.
- caption: Sam jumps out of the UH-79, lands right on the enemy LTV, and one-shots it with the RPG-7V2 — triple kill and vehicle destroyed before the smoke even clears. Sky-dropped and already winning.
- tags: ['rpg', 'vehicle', 'triple-kill', 'heli', 'parachute', 'engineer', 'obliteration', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed and killed by Blunts Legacy (M39 EMR). [11.0-16.0] Deploy screen — calls in a UH-79 transport heli. [17.0-38.0] Gunner in the UH-79 flying the map, then bails out and parachutes down. [39.0-42.0] Lands on the enemy vehicle, pulls the RPG-7V2 and lines up the shot. [43.0-45.0] Fires the RPG — BOMB DROPPED, DOUBLE then TRIPLE KILL, VEHICLE DESTROYED.

### spike.dense1fps.v2-27b clip 296 rep 0: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Triple From The Drop
- reason: After getting downed on foot, Sam deploys a UH-79, jumps out with an RPG, and lands a TRIPLE KILL + VEHICLE DESTROYED on the enemy vehicle at the intercept point — a clear multi-kill justifying play in a high-stakes Obliteration bomb objective.
- caption: Downed on foot, so Sam called in a UH-79, bailed out mid-flight, and put an RPG through the enemy vehicle at the intercept — TRIPLE KILL and vehicle destroyed in one drop. The bomb's safe now.
- tags: ['multi-kill', 'triple-kill', 'rpg', 'vehicle', 'helicopter', 'obliteration', 'objective', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed by Blunts Legacy (M39 EMR). [11.0-16.0] Respawns via the obliteration map, deploys a UH-79. [17.0-37.0] Gunner run over the map, then bails out of the heli. [38.0-43.0] Parachuting in with the RPG, lining up the enemy vehicle at the intercept. [44.0-45.0] RPG lands — TRIPLE KILL + VEHICLE DESTROYED.

### spike.dense1fps.v2-27b clip 290 rep 0: vehicle (judge wrong / regex correct; judge answer `tank` via sonnet)

- title: Came Back For The Triple
- reason: Sam gets downed early, redeployed, then rakes off a triple kill (JOHNSON FLOP, nonename, BigSugarDaddy33) in a contested fight over objective F that flips the team to 'WE HOLD ALL OBJECTIVES' — a multi-kill plus an objective hold, which clears the bar.
- caption: Downed and redeployed, Sam came straight back and raked off a triple kill to lock down F — 'we hold all objectives' popped right after. That's the fight.
- tags: ['multi-kill', 'triple-kill', 'objective', 'escalation', 'siege-of-cairo', 'assault']
- segments: [0.0-10.0] Sam pushes objective F while a teammate is downed; F neutralizing/capturing. [10.0-14.0] Sam gets downed by Sakah2k — deathcam. [15.0-22.0] Redeploy screen (Assault, Bradley) before rejoining. [23.0-31.0] Back in the fight, in a tank then on foot; F contested/losing. [32.0-45.0] Sam rakes off a triple kill and the team flips to 'WE HOLD ALL OBJECTIVES', defending F.

### spike.dense1fps.v2-27b clip 296 rep 2: kill_timing (judge wrong / regex correct; judge answer `mid_air` via sonnet)

- title: Triple From The Drop
- reason: After getting downed on foot, Sam deploys a UH-79, jumps out with an RPG, and lands a TRIPLE KILL + VEHICLE DESTROYED on the enemy vehicle at the intercept point — a clear multi-kill justifying play in a high-stakes Obliteration bomb objective.
- caption: Downed on foot, so Sam called in a UH-79, bailed out mid-flight, and put an RPG through the enemy vehicle at the intercept — TRIPLE KILL and vehicle destroyed in one drop. The bomb's safe now.
- tags: ['multi-kill', 'triple-kill', 'rpg', 'vehicle', 'helicopter', 'obliteration', 'objective', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed by Blunts Legacy (M39 EMR). [11.0-16.0] Respawns via the obliteration map, deploys a UH-79. [17.0-37.0] Gunner run over the map, then bails out of the heli. [38.0-43.0] Parachuting in with the RPG, lining up the enemy vehicle at the intercept. [44.0-45.0] RPG lands — TRIPLE KILL + VEHICLE DESTROYED.

### spike.dense1fps.v2-27b clip 290 rep 2: vehicle (judge wrong / regex correct; judge answer `tank` via sonnet)

- title: Came Back For The Triple
- reason: Sam gets downed early, redeployed, then rakes off a triple kill (JOHNSON FLOP, nonename, BigSugarDaddy33) in a contested fight over objective F that flips the team to 'WE HOLD ALL OBJECTIVES' — a multi-kill plus an objective hold, which clears the bar.
- caption: Downed and redeployed, Sam came straight back and raked off a triple kill to lock down F — 'we hold all objectives' popped right after. That's the fight.
- tags: ['multi-kill', 'triple-kill', 'objective', 'escalation', 'siege-of-cairo', 'assault']
- segments: [0.0-10.0] Sam pushes objective F while a teammate is downed; F neutralizing/capturing. [10.0-14.0] Sam gets downed by Sakah2k — deathcam. [15.0-22.0] Redeploy screen (Assault, Bradley) before rejoining. [23.0-31.0] Back in the fight, in a tank then on foot; F contested/losing. [32.0-45.0] Sam rakes off a triple kill and the team flips to 'WE HOLD ALL OBJECTIVES', defending F.

### spike.dense1fps.v2-27b clip 296 rep 1: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Triple From The Drop
- reason: After getting downed on foot, Sam deploys a UH-79, jumps out with an RPG, and lands a TRIPLE KILL + VEHICLE DESTROYED on the enemy vehicle at the intercept point — a clear multi-kill justifying play in a high-stakes Obliteration bomb objective.
- caption: Downed on foot, so Sam called in a UH-79, bailed out mid-flight, and put an RPG through the enemy vehicle at the intercept — TRIPLE KILL and vehicle destroyed in one drop. The bomb's safe now.
- tags: ['multi-kill', 'triple-kill', 'rpg', 'vehicle', 'helicopter', 'obliteration', 'objective', 'only-in-battlefield']
- segments: [0.0-8.0] On foot pushing the intercept, gets downed by Blunts Legacy (M39 EMR). [11.0-16.0] Respawns via the obliteration map, deploys a UH-79. [17.0-37.0] Gunner run over the map, then bails out of the heli. [38.0-43.0] Parachuting in with the RPG, lining up the enemy vehicle at the intercept. [44.0-45.0] RPG lands — TRIPLE KILL + VEHICLE DESTROYED.

### spike.loggjudge.v2-27b clip 297 rep 0: target (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: RPG Justice
- reason: Sam picks up the RPG-7V2, takes vehicle damage, earns SURVIVALIST and ENEMY SUPPRESSION badges under pressure, then lands the killing shot to destroy an enemy vehicle — confirmed by the VEHICLE DESTROYED banner and TANK BUSTER badge at ~42.8s.
- caption: Picked up the RPG, got pinned down, and still found the window to pop that vehicle. TANK BUSTER badge says it all.
- tags: ['vehicle', 'rpg', 'tank-buster', 'destruction', 'only-in-battlefield']
- segments: [0.0-25.0] Respawn, grab the long-range launcher, switch to RPG-7V2 [25.0-36.0] Vehicle damage, SURVIVALIST and ENEMY SUPPRESSION badges — under pressure [36.0-43.0] Killing shot: VEHICLE DESTROYED, TANK BUSTER badge

### spike.loggjudge.v2-27b clip 296 rep 0: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Parachute In, Triple Out
- reason: Sam respawns into a UH-79, bails out mid-flight, and lands a TRIPLE KILL with an RPG-7V2 vehicle destruction — a clean multi-kill with spectacle that justifies the save.
- caption: Sam bails out of the UH-79 mid-descent and immediately goes off the rails — triple kill with an RPG-7V2 vehicle kill to cap it off. Skydiving into a triple is exactly why we play this game.
- tags: ['triple-kill', 'multi-kill', 'vehicle', 'helicopter', 'parachute', 'rpg', 'only-in-battlefield']
- segments: [0.0-11.0] Downed by Blunts Legacy, deploy map opens [11.0-38.0] Respawns into UH-79 as gunner, rides the heli [38.0-44.0] Bails out, parachute descent [44.0-46.0] TRIPLE KILL + VEHICLE DESTROYED with RPG-7V2

### spike.loggjudge.v2-27b clip 297 rep 2: target (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: RPG Justice
- reason: Sam picks up the RPG-7V2, takes vehicle damage, earns SURVIVALIST and ENEMY SUPPRESSION badges under pressure, then lands the killing shot to destroy an enemy vehicle — confirmed by the VEHICLE DESTROYED banner and TANK BUSTER badge at ~42.8s.
- caption: Picked up the RPG, got pinned down, and still found the window to pop that vehicle. TANK BUSTER badge says it all.
- tags: ['vehicle', 'rpg', 'tank-buster', 'destruction', 'only-in-battlefield']
- segments: [0.0-25.0] Respawn, grab the long-range launcher, switch to RPG-7V2 [25.0-36.0] Vehicle damage, SURVIVALIST and ENEMY SUPPRESSION badges — under pressure [36.0-43.0] Killing shot: VEHICLE DESTROYED, TANK BUSTER badge

### spike.loggjudge.v2-27b clip 296 rep 2: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Parachute In, Triple Out
- reason: Sam respawns into a UH-79, bails out mid-flight, and lands a TRIPLE KILL with an RPG-7V2 vehicle destruction — a clean multi-kill with spectacle that justifies the save.
- caption: Sam bails out of the UH-79 mid-descent and immediately goes off the rails — triple kill with an RPG-7V2 vehicle kill to cap it off. Skydiving into a triple is exactly why we play this game.
- tags: ['triple-kill', 'multi-kill', 'vehicle', 'helicopter', 'parachute', 'rpg', 'only-in-battlefield']
- segments: [0.0-11.0] Downed by Blunts Legacy, deploy map opens [11.0-38.0] Respawns into UH-79 as gunner, rides the heli [38.0-44.0] Bails out, parachute descent [44.0-46.0] TRIPLE KILL + VEHICLE DESTROYED with RPG-7V2

### spike.loggjudge.v2-27b clip 297 rep 1: target (judge omitted / regex correct; judge answer `not_mentioned` via sonnet)

- title: RPG Justice
- reason: Sam picks up the RPG-7V2, takes vehicle damage, earns SURVIVALIST and ENEMY SUPPRESSION badges under pressure, then lands the killing shot to destroy an enemy vehicle — confirmed by the VEHICLE DESTROYED banner and TANK BUSTER badge at ~42.8s.
- caption: Picked up the RPG, got pinned down, and still found the window to pop that vehicle. TANK BUSTER badge says it all.
- tags: ['vehicle', 'rpg', 'tank-buster', 'destruction', 'only-in-battlefield']
- segments: [0.0-25.0] Respawn, grab the long-range launcher, switch to RPG-7V2 [25.0-36.0] Vehicle damage, SURVIVALIST and ENEMY SUPPRESSION badges — under pressure [36.0-43.0] Killing shot: VEHICLE DESTROYED, TANK BUSTER badge

### spike.loggjudge.v2-27b clip 296 rep 1: kill_timing (judge omitted / regex correct; judge answer `unclear` via sonnet)

- title: Parachute In, Triple Out
- reason: Sam respawns into a UH-79, bails out mid-flight, and lands a TRIPLE KILL with an RPG-7V2 vehicle destruction — a clean multi-kill with spectacle that justifies the save.
- caption: Sam bails out of the UH-79 mid-descent and immediately goes off the rails — triple kill with an RPG-7V2 vehicle kill to cap it off. Skydiving into a triple is exactly why we play this game.
- tags: ['triple-kill', 'multi-kill', 'vehicle', 'helicopter', 'parachute', 'rpg', 'only-in-battlefield']
- segments: [0.0-11.0] Downed by Blunts Legacy, deploy map opens [11.0-38.0] Respawns into UH-79 as gunner, rides the heli [38.0-44.0] Bails out, parachute descent [44.0-46.0] TRIPLE KILL + VEHICLE DESTROYED with RPG-7V2

### spike.seqdelta.v2-27b clip 290 rep 0: kill_count (judge correct / regex omitted; judge answer `5_plus` via sonnet)

- title: Deploy and Delete
- reason: Owner gets killed at ~11s, deploys into a Bradley, exits with the M417 A2, and rakes up 6 confirmed sniper kills in ~15 seconds (Sakah2k revenge, JOHNSON FLOP, nonename, BigBaggerDaddy35, barbarousse92, BigSugarDaddy35) while the 'WE HOLD ALL OBJECTIVES' banner pops. Textbook multi-kill sniper rampage that flips the fight.
- caption: Got deleted, deployed, and immediately turned the M417 into a lawnmower. Six kills in fifteen seconds and the whole map is ours. Sakah2k, you're welcome.
- tags: ['multi-kill', 'sniper', 'M417', 'objective', 'siege-of-cairo', 'revenge', 'conquest']
- segments: [0.0-11.0] On foot with assault rifle, fighting near objective F — gets downed and killed by Sakah2k. [12.0-22.0] Death screen and deploy map (Siege of Cairo: Exit Strategy). [23.0-25.0] Deploys into M3A3 Bradley, revenge-kills Sakah2k, exits with M417 A2. [26.0-39.0] Sniper rampage: six kills in rapid succession while objective F flips to 'WE HOLD ALL OBJECTIVES'. [40.0-45.0] Objective F neutralized, squad regrouping with a downed teammate.

### spike.seqdelta.v2-27b clip 290 rep 2: kill_count (judge correct / regex omitted; judge answer `5_plus` via sonnet)

- title: Deploy and Delete
- reason: Owner gets killed at ~11s, deploys into a Bradley, exits with the M417 A2, and rakes up 6 confirmed sniper kills in ~15 seconds (Sakah2k revenge, JOHNSON FLOP, nonename, BigBaggerDaddy35, barbarousse92, BigSugarDaddy35) while the 'WE HOLD ALL OBJECTIVES' banner pops. Textbook multi-kill sniper rampage that flips the fight.
- caption: Got deleted, deployed, and immediately turned the M417 into a lawnmower. Six kills in fifteen seconds and the whole map is ours. Sakah2k, you're welcome.
- tags: ['multi-kill', 'sniper', 'M417', 'objective', 'siege-of-cairo', 'revenge', 'conquest']
- segments: [0.0-11.0] On foot with assault rifle, fighting near objective F — gets downed and killed by Sakah2k. [12.0-22.0] Death screen and deploy map (Siege of Cairo: Exit Strategy). [23.0-25.0] Deploys into M3A3 Bradley, revenge-kills Sakah2k, exits with M417 A2. [26.0-39.0] Sniper rampage: six kills in rapid succession while objective F flips to 'WE HOLD ALL OBJECTIVES'. [40.0-45.0] Objective F neutralized, squad regrouping with a downed teammate.

### spike.seqdelta.v2-27b clip 290 rep 1: kill_count (judge correct / regex omitted; judge answer `5_plus` via sonnet)

- title: Deploy and Delete
- reason: Owner gets killed at ~11s, deploys into a Bradley, exits with the M417 A2, and rakes up 6 confirmed sniper kills in ~15 seconds (Sakah2k revenge, JOHNSON FLOP, nonename, BigBaggerDaddy35, barbarousse92, BigSugarDaddy35) while the 'WE HOLD ALL OBJECTIVES' banner pops. Textbook multi-kill sniper rampage that flips the fight.
- caption: Got deleted, deployed, and immediately turned the M417 into a lawnmower. Six kills in fifteen seconds and the whole map is ours. Sakah2k, you're welcome.
- tags: ['multi-kill', 'sniper', 'M417', 'objective', 'siege-of-cairo', 'revenge', 'conquest']
- segments: [0.0-11.0] On foot with assault rifle, fighting near objective F — gets downed and killed by Sakah2k. [12.0-22.0] Death screen and deploy map (Siege of Cairo: Exit Strategy). [23.0-25.0] Deploys into M3A3 Bradley, revenge-kills Sakah2k, exits with M417 A2. [26.0-39.0] Sniper rampage: six kills in rapid succession while objective F flips to 'WE HOLD ALL OBJECTIVES'. [40.0-45.0] Objective F neutralized, squad regrouping with a downed teammate.
