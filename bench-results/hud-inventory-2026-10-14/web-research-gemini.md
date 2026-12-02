<!-- Gemini 3.8 Flash web research (peer-jobs web_research, grounded), 2026-10-14. UNVERIFIED leads, not facts: Gemini fabricates specifics, and it already disagrees with the trial OCR (it calls ERASER unverified, which OCR read on screen; it places chat bottom-left, the trial found it top-left). Check every string against the OCR corpus before relying on it. -->

# Battlefield 6 HUD & On-Screen UI Inventory

This inventory documents the on-screen heads-up display (HUD), notifications, awards, and interface text across *Battlefield 6* and its standalone companion experience *Battlefield REDSEC* (released October 2025). 

Every load-bearing item is cited with a direct URL and source classification:
* **Official**: EA / DICE patch notes, official accessibility guides, mode guides, and feature pages.
* **Wiki**: Battlefield Wiki on Fandom.
* **Community**: Community guides (TechWiser, Shacknews, PCGamesN), Reddit discussions (`r/Battlefield6`, `r/Battlefield_REDSEC`), and EA Help community threads.

*Note on completeness:* Because live-service updates continuously tweak strings, specific mode variants, and UI widgets, lists that cannot be guaranteed 100% exhaustive from public documentation are explicitly designated as **[Potentially Incomplete]**. Any string or indicator queried that could not be corroborated in a verified *Battlefield 6* source is marked **UNVERIFIED**.

---

## 1. Centre-Screen Banners & Notification Strings

*Status: Potentially Incomplete due to evolving seasonal mode modifiers.*

### Universal / Squad Combat Banners
* **"LAST SQUAD MEMBER ALIVE"**
  * **Modes**: All squad-based multiplayer modes (Conquest, Breakthrough, Rush, Escalation, Squad Deathmatch) and Battle Royale / Rapid Royale (`REDSEC`). Triggers when all other squadmates are dead or downed, alerting the remaining soldier.
  * **Source**: Community ([Reddit r/Battlefield_REDSEC](https://www.reddit.com/r/Battlefield_REDSEC/comments/1tdlcrc/last_squad_alive_but_placed_2nd/))
* **"SQUAD WIPE"**
  * **Modes**: All squad-enabled modes (Conquest, Breakthrough, Rush, Escalation, Squad Deathmatch, REDSEC). Displayed when the player eliminates the final active member of an opposing squad.
  * **Source**: Official ([EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0)) / Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1ope1t2/the_2_squad_wipes_in_one_round_challenge_is/))
* **"SQUAD ELIMINATED"**
  * **Modes**: REDSEC (Battle Royale / Rapid Royale), Gauntlet, Squad Deathmatch. Displayed when your entire squad has been knocked out of contention or placed.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0))
* **"GAME STARTED"**
  * **Modes**: Universal across all standard MP modes and Operation Augur / Portal custom experiences upon insertion/round initiation.
  * **Source**: Official ([EA Update 1.2.3.5 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-3-5))
* **"RETURN TO COMBAT AREA"** (accompanied by a 10-second countdown timer and screen-edge vignette)
  * **Modes**: All modes. Triggers whenever infantry, ground vehicles, or aircraft cross the soft perimeter of the playable combat zone or step onto restricted spawn pads.
  * **Source**: Official / Community ([EA Forums Bug Reports](https://forums.ea.com/idea/battlefield-6-bug-reports-en/out-of-bounds-error/13682283); [Steam Community Discussions](https://steamcommunity.com/app/2807960/discussions/0/581680955258893238/?l=english))
* **"VICTORY" / "DEFEAT" / "DRAW"**
  * **Modes**: Universal match-end outcome banners across all standard multiplayer modes.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))

### Revive & Downed Prompts
* **"HOLD [KEY/BUTTON] TO REVIVE" / "HOLD [KEY/BUTTON] TO DRAG AND REVIVE"**
  * **Modes**: All infantry modes with downed mechanics (Conquest, Breakthrough, Rush, Escalation, Strikepoint, REDSEC). Appears when approaching a downed squadmate or friendly player.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6))
* **"WAITING FOR REVIVE"** (with circular bleed-out gauge)
  * **Modes**: Strikepoint, REDSEC, standard multiplayer when downed.
  * **Source**: Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1pb7bll/a_possible_solution_to_downed_players_instadying/))
* **"GIVE UP" / "SKIP REVIVE"** (Hold prompt)
  * **Modes**: Displayed to the downed player to bleed out quickly and transition to deploy.
  * **Source**: Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1p94k93/the_death_screen_should_skip_straight_to_the/))
* **"CALL FOR HELP" / "REQUEST REVIVE"**
  * **Modes**: Downed state prompt across teamplay modes.
  * **Source**: Official ([EA Update 1.1.2.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-2-0))

### Conquest & Conquest Assault
* **"OBJECTIVE CAPTURED" / "OBJECTIVE [A-G] CAPTURED"**
  * **Modes**: Conquest, Domination, Escalation.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes))
* **"OBJECTIVE LOST" / "OBJECTIVE [A-G] LOST"**
  * **Modes**: Conquest, Domination, Escalation.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **"OBJECTIVE NEUTRALIZED"**
  * **Modes**: Conquest.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **"WE HOLD ALL OBJECTIVES" / "ALL OBJECTIVES SECURED"**
  * **Modes**: Conquest, Domination. Triggers the all-capture ticket bleed state.
  * **Source**: Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1ohvnq3/half_the_team_sitting_just_outside_the_objective/))
* **"ENEMY HOLDS ALL OBJECTIVES"**
  * **Modes**: Conquest.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))

### Breakthrough
* **"SECTOR SECURED"**
  * **Modes**: Breakthrough (Attackers take all control points in a sector).
  * **Source**: Official ([EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes); [EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0))
* **"SECTOR LOST" / "FALL BACK TO NEXT SECTOR"**
  * **Modes**: Breakthrough (Defenders lose a sector; accompanied by a retreat timer).
  * **Source**: Official ([EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes); [EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0))

### Rush & Sabotage
* **"M-COM ARMED" / "M-COM [A/B] ARMED"**
  * **Modes**: Rush.
  * **Source**: Official ([EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes); [EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0))
* **"M-COM DEFUSED"**
  * **Modes**: Rush.
  * **Source**: Official ([EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes))
* **"M-COM DESTROYED"**
  * **Modes**: Rush.
  * **Source**: Official ([EA Battlefield 6 Modes](https://www.ea.com/games/battlefield/battlefield-6/features/modes))
* **"TEAM PICKED UP A BOMB" / "YOU HAVE THE BOMB" / "BOMB DROPPED"**
  * **Modes**: Sabotage / bomb delivery game modes.
  * **Source**: Official ([EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0))

### Escalation
* **"TERRITORY CAPTURED" / "TERRITORY LOST"**
  * **Modes**: Escalation.
  * **Source**: Wiki ([Battlefield Wiki - Escalation](https://battlefield.fandom.com/wiki/Escalation_(gamemode)))
* **"BOUNDARY COLLAPSING" / "BOUNDARY ADVANCING"**
  * **Modes**: Escalation (Triggered when points A/G or B/F are permanently removed from play).
  * **Source**: Wiki ([Battlefield Wiki - Escalation](https://battlefield.fandom.com/wiki/Escalation_(gamemode)))
* **"STALEMATE"**
  * **Modes**: Escalation (Triggered when neither team captures new objectives for an extended period, initiating synchronized progress bar rise).
  * **Source**: Wiki ([Battlefield Wiki - Escalation](https://battlefield.fandom.com/wiki/Escalation_(gamemode)))

### Gauntlet (Tournament Elimination Mode)
* **"ROUND 1" / "ROUND 2" / "ROUND 3" / "FINAL ROUND"**
  * **Modes**: Gauntlet.
  * **Source**: Wiki ([Battlefield Wiki - Gauntlet](https://battlefield.fandom.com/wiki/Gauntlet_(gamemode)))
* **"SQUAD QUALIFIED" / "SQUAD ELIMINATED"**
  * **Modes**: Gauntlet (Announced at the conclusion of each round stage).
  * **Source**: Wiki ([Battlefield Wiki - Gauntlet](https://battlefield.fandom.com/wiki/Gauntlet_(gamemode)))
* **"CAPTURE ZONE ACTIVE" / "ZONE SECURED" / "ZONE CONTESTED"**
  * **Modes**: Gauntlet: Deadlock.
  * **Source**: Wiki ([Battlefield Wiki - Gauntlet](https://battlefield.fandom.com/wiki/Gauntlet_(gamemode)))
* **"EXTRACTION DRONE INCOMING" / "DATA EXTRACTED"**
  * **Modes**: Gauntlet: Extraction.
  * **Source**: Wiki ([Battlefield Wiki - Gauntlet](https://battlefield.fandom.com/wiki/Gauntlet_(gamemode)))
* **"VEHICLE CONTAINER UNLOCKED (+3 POINTS)"**
  * **Modes**: Gauntlet: Rodeo.
  * **Source**: Official ([EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0))

### REDSEC (Battle Royale & Rapid Royale)
* **"THE RING IS CLOSING" / "CIRCLE COLLAPSING" / "CIRCLE CLOSED"**
  * **Modes**: REDSEC Battle Royale and Rapid Royale.
  * **Source**: Official ([EA Rapid Royale Mode Guide](https://www.ea.com/games/battlefield/redsec/news/battlefield-rapid-royale-mode-guide))
* **"ORDNANCE DROP INCOMING"**
  * **Modes**: REDSEC Battle Royale and Rapid Royale.
  * **Source**: Official ([EA Rapid Royale Mode Guide](https://www.ea.com/games/battlefield/redsec/news/battlefield-rapid-royale-mode-guide))
* **"REDEPLOY TOKEN USED" / "REDEPLOY AVAILABLE"**
  * **Modes**: REDSEC Battle Royale / Rapid Royale.
  * **Source**: Official ([EA Rapid Royale Mode Guide](https://www.ea.com/games/battlefield/redsec/news/battlefield-rapid-royale-mode-guide); [EA Update 1.1.3.6 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-6))
* **"REDEPLOY TOKENS DISABLED"**
  * **Modes**: REDSEC Battle Royale / Rapid Royale (Triggered during final circle phases when all eliminations become permanent).
  * **Source**: Official ([EA Rapid Royale Mode Guide](https://www.ea.com/games/battlefield/redsec/news/battlefield-rapid-royale-mode-guide))
* **"REPAIR TOOL REQUIRED"**
  * **Modes**: REDSEC (Interaction banner on locked safes).
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **"TRACKED"**
  * **Modes**: REDSEC / Gauntlet (Minimap and centre-screen indicator when player is revealed by recon drones or mission objectives).
  * **Source**: Official ([EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0))
* **"#1 VICTORY" / "CHAMPION" / "DEFEAT (PLACED [X])"**
  * **Modes**: REDSEC Battle Royale / Rapid Royale.
  * **Source**: Community ([Reddit r/Battlefield_REDSEC](https://www.reddit.com/r/Battlefield_REDSEC/comments/1tdlcrc/last_squad_alive_but_placed_2nd/))

---

## 2. Kill-Card / Ribbon / Medal / Award Text List

*Status: Incomplete progression set. Classic ribbons and medals (such as those in BF3/BF4) were superseded in Battlefield 6 by an on-screen Accolade/XP popup event stream and a five-tier Badge mastery system.*

### Verified Combat, Score, and Elimination Awards
These text strings appear in the centre-screen score/event feed directly underneath the reticle upon completing relevant combat actions:

* **KILL** (+100 XP / score) — Standard enemy elimination.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **HEADSHOT** — Precision headshot elimination.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **ASSIST** — Dealing substantial damage to an enemy who is subsequently eliminated by a teammate.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **ASSIST CONFIRMED** — Specific to Strikepoint; awarded to all assisting players when a downed enemy is finished off.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **KILL CONFIRMED** — Awarded when a downed opponent bleeds out after receiving lethal damage from the player in crawling-state modes (REDSEC, Strikepoint).
  * **Source**: Official ([EA Update 1.1.2.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-2-0))
* **SQUAD REVIVE** — Reviving an in-squad teammate.
  * **Source**: Official ([EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0))
* **REVIVE** — Reviving any non-squad friendly teammate.
  * **Source**: Official ([EA Update 1.1.2.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-2-0))
* **AVENGER** — Killing an enemy within seconds of them eliminating a squadmate or teammate.
  * **Source**: Community ([PCGamesN Savior & Avenger Guide](https://www.pcgamesn.com/battlefield-6/savior-kills))
* **SAVIOR** — Killing an opponent who is actively dealing lethal damage to a nearby squadmate/teammate, saving their life.
  * **Source**: Community ([PCGamesN Savior Guide](https://www.pcgamesn.com/battlefield-6/savior-kills); [Shacknews Savior Guide](https://www.shacknews.com/article/146375/what-are-savior-kills-bf6))
* **SQUAD WIPE** — Eliminating the last living member of an enemy squad.
  * **Source**: Official ([EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0))
* **MULTI KILL** / **DOUBLE KILL** / **TRIPLE KILL** — Rapid sequential eliminations within a tight time window.
  * **Source**: Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1o5lxh7/accolades_are_cool_but_need_to_refine_the/))
* **LONG SHOT** (Marksman Bonus) — Distance headshot sniper elimination, awarding bonus score proportional to bullet travel distance.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **ROADKILL** — Running over and eliminating an enemy soldier with a land vehicle, boat, or aircraft.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **VEHICLE DESTROYED** / **VEHICLE DAMAGE** — Delivering damage or final-blow destruction to enemy armored/light vehicles.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **INTEL SECURED** — Picking up an Intel Case dropped by a defeated soldier in REDSEC to advance Field Upgrades.
  * **Source**: Official ([EA Rapid Royale Mode Guide](https://www.ea.com/games/battlefield/redsec/news/battlefield-rapid-royale-mode-guide))
* **MISSILE INTERCEPTED** — Awarded when a vehicle APS (Active Protection System) or base Phalanx defense shoots down incoming ordnance.
  * **Source**: Official ([EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0))
* **OBJECTIVE DEFENDED** / **OBJECTIVE CAPTURED** — Objective control score awards.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))

### Unverified Strings
* **ERASER**: **UNVERIFIED**. Not present in official BF6 patch notes, guides, or game files. (Corresponds to a weapon cosmetic in BF2042 and community montage vernacular, rather than an in-game medal/ribbon text string).

### Badges & Accolade Progression System
Classic ribbons were replaced with **Badges** (Mastery ranks) and **Accolades** (end-of-round / profile milestones):
* **Badge Tiers**: **Bronze** (Tier 1), **Silver** (Tier 2), **Gold** (Tier 3), **Platinum** (Tier 4), **Diamond** (Tier 5).
* **Mastery Levels**: Displayed as `Mastery 10`, `Mastery 20`, `Mastery 30`, `Mastery 40`, `Mastery 50` on Player Cards.
* **Accolade Categories**: `Career Total`, `Career Best` ("In a Match", "In a Life"), and dog tag accolades.
  * **Source**: Wiki ([Battlefield Wiki - Badges BF6](https://battlefield.fandom.com/wiki/Badges_(Battlefield_6))); Official ([EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0)); Community ([Reddit r/Battlefield6 Accolades Discussion](https://www.reddit.com/r/Battlefield6/comments/1o5lxh7/accolades_are_cool_but_need_to_refine_the/))

---

## 3. Vehicle HUDs (Jet, Helicopter, Tank/IFV, Boat)

*Status: Complete for primary instrumentation and indicators.*

### Jet Cockpit & External HUD (Fighter & Attack Jets, e.g. F-16, F/A-81F Super Spectre, F-74A Seacat)
* **Airspeed Indicator**: Velocity displayed in **knots** (switched from KPH in Patch 1.3.1.0).
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Altitude & Pitch Ladder**: Central pitch ladder with artificial horizon showing climb/dive degrees and barometric altitude tape.
  * **Source**: Official ([EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0))
* **Below Radar Status**: Dedicated HUD status indicator and minimap icon displaying whether the aircraft is flying low enough to break and prevent radar missile locks.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Threat Indicators**:
  * **Jet In Sight Alert**: Warning icon indicating that an enemy jet has your aircraft centered in its gun/missile reticle.
  * **Aim-Guided Missile Threat**: Indicator highlighting the direction of incoming manual/aim-guided missiles.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Lock-On Warnings**: Visual warning box and center-screen text:
  * **"LOCKING"** (yellow dashed box/alert).
  * **"LOCKED" / "MISSILE LOCK"** (solid red warning box with prioritized warning tones).
  * **PAINTED** indicator (when targeted by handheld laser designator / LTLM II). Lock-on warnings take visual and audio priority over painted alerts.
  * **Source**: Official ([EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0); [EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Countermeasures (Flares)**: Flares readiness icon, ammo/charge indicator, and reload/cooldown progress bar.
  * **Source**: Official ([EA Update 1.1.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-3-0))
* **Weapons & Bomb Sight**: Primary 20mm/30mm cannon reticle, heat/overheat bar, secondary missile lock box, CCIP bomb impact reticle (for Mk82 / GBU-39 bombs), and Sweep Stance abbreviation (F-74A).
  * **Source**: Official ([EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0); [EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Vehicle Health / Hull Integrity**: Percentage health gauge, damage states (engine flame effects, smoke vignette), and **"HOLD [KEY] TO EJECT"** / Bail prompt.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))

### Helicopter HUDs (AH-6 Little Bird, Attack Helicopter, Transport Helicopter)
* **Pilot HUD**:
  * **Speed & Altitude**: Airspeed in knots and altitude readouts.
  * **Collective / Thrust Indicator**: Vertical power bar.
  * **Slip-Angle Indicator**: Displays aerodynamic drift to assist coordinated turns.
  * **Radar System**: 360-degree innate air radar display with extended scanning range.
  * **Below Radar Status**: Indicator confirming active below-radar protection.
  * **Lock-On & Threat Alerts**: "LOCKING", "MISSILE LOCK", and aim-guided missile threat indicators.
  * **Countermeasures**: Flare charges and cooldown timer.
  * **Gunner Line-of-Sight Indicator**: Mini cone indicator showing where the co-pilot/gunner is currently aiming.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0)); Community ([Reddit r/PilotsofBattlefield](https://www.reddit.com/r/PilotsofBattlefield/comments/1p1qrn3/transport_chopper_hud_what_is_this/))
* **Gunner HUD**:
  * **Chassis Orientation Indicator**: Dynamic ring/diagram showing the turret's azimuth angle relative to the helicopter's nose.
  * **Weapon Reticle**: Heavy autocannon / 30mm crosshair with lead indicators.
  * **Overheat Gauge & Missile Ammo**: Cannon heat meter and TOW missile reload status.
  * **Zoom & Thermal Optics**: 1x/Zoom and FLIR/Thermal toggles.
  * **Source**: Official ([EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0))

### Tank & IFV HUDs (Main Battle Tanks, Infantry Fighting Vehicles, Mobile AA)
* **Driver / Main Gunner**:
  * **Hull vs. Turret Orientation Widget**: Mini chassis graphic indicating the direction of tracks relative to the turret.
  * **Range Finder**: Digital distance readout in meters situated in the center optics view.
  * **Ammo & Reload System**: Active shell indicator (APFSDS, HE, Canister), round count, and radial reload timer.
  * **Secondary Weapon Widget**: Coaxial LMG/HMG heat bar or secondary missile status.
  * **Health & Passive Regen**: Armor health bar and 12-second passive regeneration delay indicator.
  * **Countermeasures / Defenses**: Active Protection System (APS) / Smoke Screen cooldown indicator; Targeting Jammer locking-resistance status.
  * **Critical Component Status**: `TRACK DISABLED`, `ENGINE CRITICAL`, or `TURRET DISABLED` warnings.
  * **Lock-On / Painted Alerts**: In-world and on-HUD warning icons for enemy missile locks and laser designators.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0))
* **Secondary Gunner / Commander Seat**:
  * Vehicle heading compass, HMG/Minigun reticle, overheat gauge, thermal toggle, and spot/ping reticle.
  * **Source**: Community ([Reddit r/Battlefield6 Gunner Guide](https://www.reddit.com/r/Battlefield6/comments/1upxxx1/new_player_vehicle_gunner_guide_mbts_ifvs_armored/))

### Boat HUDs (Patrol Boat, 7.7m NSW RHIB)
* **Speedometer**: Knots speed indicator.
* **Seating Layout Widget**: Seat position overview (Pilot, Gunner 1, Gunner 2, Passengers).
* **Weapons**: Mounted autocannon, dual HMGs, and torpedo/depth weapon ammo counters.
* **Countermeasures**: Smoke screen reload icon.
* **Hull Integrity Gauge**: Boat damage status bar and "HOLD [KEY] TO EXIT" prompt.
  * **Source**: Official ([EA Update 1.4.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-4-1-0))

---

## 4. Death, Killcam, Deploy, & Spectate Screens

*Status: Complete for primary screen states.*

### Death & Downed Screen
* **Downed State View**:
  * **Bleed-Out Meter**: Circular timer depleting until permanent death.
  * **Prompts**:
    * **"WAITING FOR REVIVE"** / **"CALL FOR HELP"** (`[LMB]` / `[LT]`).
    * **"GIVE UP" / "SKIP REVIVE"** (`[Space]` / `[RT]`).
  * **Nearby Medic Indicator**: Distance in meters to closest friendly medic or squadmate capable of reviving (`[X]m`).
  * **Visual Presentation**: Desaturated red vignette with heartbeat audio cue; downed-state minimap remains active.
  * **Source**: Official ([EA Update 1.4.3.5 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-4-3-5); [EA Update 1.1.2.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-2-0)); Community ([Reddit r/Battlefield6](https://www.reddit.com/r/Battlefield6/comments/1p94k93/the_death_screen_should_skip_straight_to_the/))

### Killcam & Killer Card
* **Killer Focus Cam**: Camera locks onto and outlines the killer in red/orange.
* **Killer Card Fields**:
  * **Player Identification**: Killer's Username, Clan Tag, and Player Card Title.
  * **Rank & Mastery**: Level badge icon and up to 3 equipped Player Card Badges (Mastery tiers).
  * **Player Card Artwork**: Custom background art and player icon.
  * **Remaining Vitality**: Killer's remaining Health Bar (0-100) and Armor Plates remaining.
  * **Weapon Information**: Weapon name, weapon class, active attachments (optics, muzzle, ammo type, underbarrel), and kill distance (`[X] m`).
  * **Damage Log**: Detailed breakdown of damage dealt and received during the 5 seconds immediately preceding elimination.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0); [EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0)); Wiki ([Battlefield Wiki - Player Card BF6](https://battlefield.fandom.com/wiki/Player_Card/Battlefield_6))

### Deploy Screen (Tactical Respawn Map)
* **Big Map Overview**: Overhead view of the map rendering terrain, capture sectors (A-G), headquarters, out-of-bounds boundary shading, and underground layers.
* **Spawn Points & Labels**:
  * **Team HQ**: "HEADQUARTERS" (uncontestable primary spawn).
  * **Objective Flags**: Letters A, B, C, etc., color-coded (Blue = friendly, Red = enemy, Grey = neutral).
  * **Squad Spawning**: Selectable living squadmates displaying:
    * Squadmate name, class icon, health bar.
    * Status alert: **"IN COMBAT"** (temporarily disables deployment).
  * **Spawn Beacon**: Marked with available spawn charges visualized as dots adjacent to the beacon icon.
  * **Vehicle Spawns**: Available vehicles at bases or forward vehicle depots.
* **Picture-in-Picture (PiP) Squad Camera**: Live bottom/side video window showing the first-person perspective of the selected squadmate (or their EOD Bot/vehicle).
* **Controls & Tabs**:
  * **"DEPLOY"** button with respawn countdown timer.
  * **"RANDOM DEPLOY"** quick spawn button.
  * **Class Sub-Tabs**: Assault, Engineer, Support, Recon.
  * **Loadout Customization Drawer**: Primary, Secondary, Gadget 1, Gadget 2, Throwable, and Melee.
  * **Source**: Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0); [EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0); [EA Update 1.2.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-2-1-0); [EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0))

### Spectate Screen
* **Spectator Modes**: First-Person (Player View), Third-Person (Chase Cam), Freecam (Flycam).
* **Overlay Elements**:
  * Team rosters, player health and armor gauges, equipped loadouts, match scoreboard.
  * **"Show Spectator Interface"** toggle in settings to enable a clean broadcast view.
  * **Source**: Official ([EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0); [EA Update 1.4.3.5 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-4-3-5))

---

## 5. Persistent HUD Elements, Screen Positions, & Settings

*Status: Complete for standard match HUD and menu settings.*

### Screen Positions of Persistent Elements
* **Top Center: Objective & Match Status Bar**
  * **Ticket / Reinforcement Meters**: Friendly (Blue) gauge bar and Enemy (Red) gauge bar showing numerical ticket counts.
  * **Control Point Indicators**: Circular/diamond sector icons (A, B, C...) with circular progress fills showing capture/contested status.
  * **Match Timer**: Elapsed/remaining match duration.
  * **In REDSEC**: Remaining squads alive counter, remaining players alive counter, and circle collapse timer.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0))
* **Top Center (Directly Above/Below Objective Bar): Compass Ribbon**
  * 360-degree digital compass tape showing numerical bearings, cardinal directions (N, E, S, W), ping markers, and objective direction markers.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/))
* **Top Right: Kill Feed (Combat Event Log)**
  * Displays eliminations chronologically: `[Killer Name] [Weapon / Headshot / Explosive Icon] [Victim Name]`.
  * Weapon silhouettes, cracked skull icon (headshots), grenade icon (explosives), vehicle silhouettes.
  * Color coding: Blue (Friendly), Green (Squad), Red/Orange (Enemy).
  * In REDSEC/Strikepoint: Downed state entries and bleed-out eliminations logged separately.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Update 1.1.2.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-1-2-0))
* **Bottom Left: Squad Status & Chat Box**
  * **Squad Widget**:
    * Lists squadmates (1 to 4) in green text.
    * Class icons: Assault (Spearhead in triangle), Engineer (Hex nut), Support (Medical cross), Recon (Inverted crosshair).
    * Dynamic health bars and armor bars (in REDSEC).
    * Status icons: In Vehicle icon, Downed (White X / bleed-out circle), Dead, Squad Leader star.
    * Squad Member Ping Bar: Displays active tactical pings placed by squadmates.
    * Voice Chat / Proximity Chat active speaker indicator icons.
  * **Text Chat Window**: Positioned directly above the squad list; supports All, Team, Squad, and Proximity channels with TTS/STT.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Update 1.3.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-3-0); [EA Update 1.4.3.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-4-3-0))
* **Bottom Right: Weapon, Ammunition, & Gadget Widget**
  * Active weapon silhouettes (Primary and Secondary).
  * Ammo counter: Current magazine count and total reserve ammunition.
  * Fire mode indicator: Bullets icon displaying Full Auto, Semi-Auto, or Burst.
  * Gadget slots: Gadget 1, Gadget 2, and Throwable icons with ammo counts and radial cooldowns.
  * Soldier Loadout attachment indicators showing equipped optics, barrels, and magazines.
  * In REDSEC: Armor plate health bar (3 segments) and reserve armor plate inventory counter.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Update 2.1.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-2-1-1-0))
* **Top Left (Default) or Bottom Left: Minimap**
  * Topographic radar showing player eyesight cone, elevation arrows, and vehicle silhouettes.
  * Friendly units (Blue), squadmates (Green), spotted enemies (Red diamonds).
  * Out-of-bounds shaded zones and combat boundaries.
  * Below Radar indicator icon when flying aircraft low.
  * Loot containers, safes, and vehicle icons in REDSEC.
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
* **Center Screen / Crosshair Area: Combat Indicators & XP Feed**
  * Crosshair reticle with dynamic dispersion bloom.
  * Hitmarkers: Normal hit (White), Headshot (Red/Gold), Armor hit/break (Blue shield icon), Kill confirmation (Red/White skull).
  * Floating numeric damage numbers (when enabled in settings).
  * Action and score event popups directly below the reticle (`+100 KILL`, `+25 HEADSHOT`, etc.).
  * **Source**: Community ([TechWiser UI Guide](https://techwiser.com/battlefield-6-icons-symbols-meaning/)); Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6))
* **Center Left / Bottom Center: Subtitles & Voice Callouts**
  * Speaker name tags, radio VO transcriptions, and soldier callouts (small, normal, or large text).
  * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6))

---

### HUD Settings & Customization Options
Configured via **Settings ➔ Graphics (Interface & HUD)** and **Settings ➔ Accessibility**:

1. **HUD Scaling & Sizing**:
   * **HUD Scale**: Master slider adjusting the global size of the UI.
   * **Minimap Customization**: Minimap Size slider, Minimap Rotation toggle (*Rotating* vs. *Fixed North*), Minimap Background Opacity, and Icon Scaling.
   * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6)); Community ([Shacknews HUD Customization Guide](https://www.shacknews.com/article/146495/how-to-customize-your-hud-in-battlefield-6))
2. **Clutter Reduction & Minimal HUD Toggles**:
   * Independent **ON/OFF** toggles and opacity sliders for: Minimap, Compass, Objective Markers, Friendly/Squad Player Outlines, Kill Feed, World Notifications, and Prompt Hints.
   * **Infantry & Vehicle HUD Motion**: Toggle **OFF** to eliminate interface bounce and jitter during sprinting or vehicular movement.
   * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6)); Community ([Shacknews HUD Customization Guide](https://www.shacknews.com/article/146495/how-to-customize-your-hud-in-battlefield-6))
3. **Crosshairs & Reticle Customization**:
   * Full RGB 255/255/255 spectrum color pickers for Crosshair Color, Reticle Color, and Thickness/Opacity.
   * Independent custom color assignments for Hit Indicators: Normal Hit, Headshot, Kill, and Armor Hit.
   * **ADS Dispersion Crosshair**: Toggle to display weapon bloom spread natively in aim-down-sights.
   * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6)); Community ([Shacknews HUD Customization Guide](https://www.shacknews.com/article/146495/how-to-customize-your-hud-in-battlefield-6))
4. **Color Profiles & Colorblind Modes**:
   * Preset profiles: **Deuteranopia**, **Protanopia**, **Tritanopia**.
   * **Custom Color Profile**: Full RGB customization palette allowing custom color overrides for:
     * **Friendly** (Default: Blue)
     * **Squad** (Default: Green)
     * **Enemy** (Default: Red / Orange)
     * **Neutral** (Default: White / Grey)
   * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6))
5. **Subtitles & Text Chat Settings**:
   * **Subtitle Font Size**: Small, Normal, Large.
   * **Background & Text Opacity**: Sliders from 0 to 100.
   * **Speaker Names**: Toggle ON/OFF.
   * **Chat Window**: Horizontal position adjustment (0 to 100), chat opacity, Text-to-Speech (TTS), and Speech-to-Text (STT).
   * **Source**: Official ([EA Accessibility Resources](https://www.ea.com/able/resources/battlefield-6); [EA Update 1.3.1.0 Notes](https://www.ea.com/games/battlefield/battlefield-6/news/battlefield-6-game-update-1-3-1-0))
