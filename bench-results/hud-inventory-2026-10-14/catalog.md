# HUD element catalog: every READY Battlefield 6 clip (282 clips, OCR evidence)

Every on-screen text element that full-frame RapidOCR found at 1 fps across all 282 READY Battlefield 6 clips (160 Devon, 122 Sam; clip ids 3–310), grouped into stable screen regions and labelled by hand from the strings each region carries. **Meanings and value notes are pending the model pass**: they are this author's reading of the OCR strings, not a model's or a human's look at the frames, and the DGX vision answers stored for 62 clips are not used (`sonnet-vs-ocr-trial.md` found that model wrong about what elements mean about one time in five). Imagery that carries no text (minimap, squad status icons, hit markers, damage vignette, weapon icons, vehicle reticles) is out of reach of this pass; `frame_selection.json` picks the frames for a model to inventory it.

How to read the tables:

- **Box** is `(x, y, w, h)` on the 1280x720 rendition, with the same box on the 0–1000 grid in brackets (`[x0, y0, x1, y1]`). Boxes are the median of the per-clip OCR clusters (`aggregate.json` `regions`), or of the string hits for the bands.
- **Clips** is how many of the 282 clips show the string at least once (from `aggregate.py --find`, which matches OCR strings exactly or within a 0.9 similarity ratio). Counts in "n boxes / m clips" form count every 1 fps OCR box.
- **On screen** is the median and maximum longest run in seconds at 1 fps, so a 1 s run means "seen on one frame".
- **Conf** is the mean RapidOCR confidence of the region's boxes.
- **Read today** says whether `hud/games.py` `_BF6` (version 1) reads it: `feed_box` (940, 18, 330, 280), `label_box` (192, 410, 384, 135) with `label_vocab`/`ribbon_vocab`, `card_box` (1011, 439, 256, 263) gated on the DAMAGE LOG template, the `player_card`/`damage_log`/`deploy`/`customize` templates, and black-frame luma.
- Mode names come from the clip's own text (`aggregate.json` `clip_tags.mode`); see [Modes](#modes-in-the-corpus).

## Not read today, ranked by value

| # | Element | Box | Kind | Strings seen (clips) | Modes | On screen | OCR | Value note (pending the model pass) |
|---|---|---|---|---|---|---|---|---|
| 1 | **Centre banner row** | (520, 197, 260, 30) [406, 274, 609, 315] | event banner, centred | `SQUAD WIPE` (51; 41 in the row, often read `SOUAD WIPE`, with an `XX` icon left of it), `ENEMY SQUAD LOCATIONS REVEALED` (12), `MISSION IS HALF OVER` (11), `MISSION COMPLETED` (9), `AIRDROPPING REWARDS` (9), `LAST SQUAD MEMBER ALIVE` (7: 36, 64, 68, 75, 76, 126, 294), `WE HAVE TAKEN THE LEAD` (7, also in the upper row), `TERMINATED` (6), `<squadmate> DOWNED` / `<squadmate> DEAD` (`REDFOX13 DOWNED` 5, `ZIMM DOWNED`, `WOLFRUNNER DOWNED`), `RETURN TO COMBAT AREA` (5: 4, 26, 201, 202, 244), `DEFEAT IS IMMINENT` (3) / `VICTORY IS IMMINENT` (1), `SECOND CHANCE DISABLED` (4), `RING PREDICTION ACTIVE` (4), `SQUADS REMAIN` (4), `BOMB DROPPED` (4), `ENEMY PICKED UP A BOMB` (3), `OBJECTIVE ARMED` (3), `KEY ACQUIRED` (3), `60 SECONDS LEFT` (3), `<name> DECRYPTED A BEACON` (3), `I SEE YOU DOWNED` / `I SEE YOU REDEPLOYED`, `MOBILE RESPAWN PLACED` (1), `TEAM PICKED UP A BOMB` (2) | all | 3 s median, up to 12 s | conf 0.93–0.96; one-letter slips (`SOUAD`, `REVEALEU`) | **Highest.** States the stakes or the payoff in words: last alive and `<squadmate> DOWNED` are a clutch's setup, squad wipe its payoff, defeat/victory imminent and 60 seconds left are endgame stakes, return to combat area is a joke's setup or a death's cause. One centred OCR crop per frame (about 400x60 px) reads it. The row also carries world prompts (`PING`, `PICK UP`, `CAPTURE`, `DEFEND`) when the crosshair passes markers, so a reader needs a vocabulary, not "any text". |
| 2 | **Downed screen** | `REQUEST REVIVE` (449, 555, 141, 22) [351, 771, 461, 801]; `SKIP (HOLD)` (690, 555, 113, 23); `NEARBY MEDICS` + `0NNm <name>` (581, 602, 117, 21) and (393–640, 636, 150, 52); `MAN DOWN` (580, 600, 120, 22) [453, 833, 547, 864] | downed state text | `REQUEST REVIVE` (58), `SKIP (HOLD)` (56), `NEARBY MEDICS` (37), `015m MommyMoth`-style medic distances, `MAN DOWN` (33), `GETTING REVIVED BY <name>` (6: 22, 48, 72, 114, 221, 279), `DAMAGE DEALT` (14) | all with a down | 4–5 s median, up to 20 s | conf 0.96–0.98 | **High.** The down itself is already marked by the PLAYER CARD template, but `GETTING REVIVED BY <name>` names the squad save as it happens, and the medic distance says whether a revive is coming. `MAN DOWN` at the same spot appears in 33 clips; whether it is the player's own down or a squadmate's needs the model pass. |
| 3 | **Squad list status words** | (225, 560, 128, 137) [176, 778, 276, 968] | text beside squad names | names (`WolfRunner` 115 clips, `redfox13` 63), `DOWNED` (70 clips in the corpus, 56 of them in the squad list), `DEAD` / `× DEAD` (57), `DEPLOY REQUESTED` (3) | all | names persistent (20 s median); a status word lasts as long as the state | names 0.9–0.99, status 0.9+ | **High.** The trial thought member status was icons only; the OCR reads the words `DOWNED` and `DEAD` beside the names. A per-member alive/downed/dead timeline is what makes a clutch (everyone else down) or a squad save (a downed mate back up). Reading it is a crop and a two-word vocabulary. |
| 4 | **Round result banner** | (480, 314, 314, 80) [375, 436, 620, 547], text height ~77 px | large end-of-round text | `VICTORY` (17), `QUALIFIED` (5) / `6 TEAMS QUALIFIED`, `SQUAD ELIMINATED` (5), `4TH PLACE` (3), `31ST PLACE` (1), `WINNERS` (2), `DEFEAT` (3, top right at (1161, 34) as well) | Gauntlet rounds, REDSEC, all-out warfare | 3 s median, up to 11 s | conf 1.0 | **High.** The match or round outcome: a win is a story's payoff, `SQUAD ELIMINATED` its end. Also where the auto editor's trailing cut should land (after this banner the clip is menus). |
| 5 | **Lock and missile warnings** | (571, 536, 135, 22) [446, 744, 552, 775] | centred warning text | `INCOMING` (29), `LOCKING` (12), `LOCKED` (7), `PAINTED` (3) / `PAINTING` (2), `BLOCKED` (2) | vehicles, mostly air | 3 s median | conf 0.95–0.99 | **Medium-high.** An air fight's stakes in words: a lock-on and a missile in flight, the setup of a dodge or a crash. Seen in 16 clips (4, 5, 26, 73, 86, 110, 111, 201, 202, 241, 245, 254, 272, 280, 282, 304). |
| 6 | **Vehicle seat key hints** | ground driver (690–770, 600–675): `ACCELERATE`, `BRAKE(S)`, `BOOST`, `HORN`; heli pilot (545, 627) `ASCEND` + (750, 611) `L CTRL DESCEND`; jet (507, 626) `AFTERBURNER BUTTON 7`; turret (531, 675) `LOCK TURRET`; optics (510, 627) `CHANGE VIEW MODE`, `CHANGE ZOOM`; every seat (715, 643 / 675) `E EXIT` (read `BEXIT`/`EEXIT`) + `CAMERA` | key-hint strip, bottom centre | see [Rare situations](#rare-situations) for the clip lists; `E EXIT` is in 80 clips | vehicles | runs as long as the seat (7–14 s median, up to 45 s) | conf 0.9–1.0; the key glyph fuses into the word (`BEXIT`, `MACCELERATE`) | **Medium-high.** The cleanest available signal of *which* vehicle seat the player is in, every frame: "Only in Battlefield" vehicle chaos needs that setup, and the auto editor could keep a vehicle approach as context. The strip is in a fixed place; a word vocabulary reads it. |
| 7 | **Squad event toasts** | (800, 405, 140, 20) [625, 562, 734, 590] and rows below | right-of-centre toast list | `<squadmate> KILL` (43 clips with `KILL`, e.g. `RICKSWETT KILL`, `JOLLYGREENHOWIE KILL`), `YOUR SQUAD ENEMY CRASHED` (7), `YOUR SQUAD DRIVES EXTRACTED` (4), `YOUR SQUAD TERMINAL CONTROL` (3), `STOCKPILE DESTROYED` (6), `<name> CAPTURED CACHE`, `ENEMY TAKEDOWN` (4), `SURVIVAL WHILE TARGETED` (2), loot pickups (`ARMOR PLATE` 15, `ASSAULT RIFLE AMMO x40` 10, `GUNSMITH KIT` 7, `SUPERIOR VEHICLE KEYCARD` 3) | REDSEC, Gauntlet | 3–5 s | conf 0.92–0.96 | **Medium.** Squadmates' kills and the squad's objective events; `YOUR SQUAD ENEMY CRASHED` is a vehicle-kill payoff. The loot lines are noise for detection. |
| 8 | **Upper status row** | (571, 97, 140, 18) [446, 135, 555, 160] | team-state line | `CAPTURE MISSILE BATTERIES TO DESTROY THE ENEMY CARRIER` (8), `WE HAVE TAKEN THE LEAD` (7), `THE ENEMY HOLDS MORE OBJECTIVES` (3), `OUR CARRIER IS BREACHED` (2), `DEFEND THE FINAL OBJECTIVE` (2), `WE HOLD ALL OBJECTIVES` (1: 290), `OVERTIME` (1: 7), `DEFUSE THE BOMB` (1: 226), `2 DEFENDER STILL RETREATING` (1) | all-out warfare | up to 45 s | conf 0.94–0.97 | **Medium.** Which side is winning and what is at stake (final objective, carrier breached, overtime). Context for captions and stakes for a defence or a comeback. |
| 9 | **Capture / interaction status** | (597, 165, 92, 20) [466, 229, 539, 257] | status word over the objective | `CONTESTED` (20), `NEUTRALIZING` (10), `LOSING` (8), `CAPTURING` (7), `CAPTURED` (5), `HACKING NN%` (2), `DECRYPTING NN%` (5), `SECURING NN%`, `N DATA DRIVE(S)` (5), `TARGETED` (3), `SIGNAL LOST` (2), `CARRYING` (1), `WAITING TO DEPLOY...` (2) | objective modes | up to 32 s | conf 0.96 | **Medium.** The player is on an objective and how it is going (contested vs capturing); a capture under fire is a sweaty resolution. |
| 10 | **Spectate screen** | (560, 548–572, 172, 30) [438, 761, 572, 806] + `REPORT PLAYER` (639, 675) | screen text | `SPECTATING` + the spectated player's name (6: 65, 79, 187, 188, 189, 190), `R REPORT PLAYER` (6), `AWAITING REDEPLOYMENT` (5, top centre) | REDSEC after a squad wipe | up to 45 s | conf 0.95 | **Medium for the auto editor.** Marks dead time after the player's own death (spectating a squadmate or the killer): a cut candidate unless the squadmate's play is the story. |
| 11 | **Objective line + timer (top centre)** | (548, 43, 186, 49) [428, 60, 573, 128] | objective text | Gauntlet: `SECURE A BOMB` (11), `SECURE DATA DRIVES` (9), `TAKE DOWN ENEMIES & DESTROY STOCKPILES` (9), `RETRIEVE A BEACON` (8), `SECURE A TANK` (7), `EXTRACT DATA DRIVES` (6), `SECURE ZONES` (5), `CAPTURE AND CONTROL TERMINALS` (4), `KILL ENEMY KEY OPERATIVES` (4), `DOUBLE POINTS` (10); REDSEC: `SELECT MISSIONS mm:ss` (35), `NEW MISSIONS` (23), `DECRYPT BEACONS [n/2]` (7); Obliteration: `00:35 AWAITING BOMB LOCATION` (4), `RETRIEVE THE BOMB` (5); `YOU ARE THE ENEMY'S TARGET` (4: 125, 179, 180, 228) | per mode | persistent (12 s median, up to 45 s) | conf 0.96; long strings read well | **Medium.** The mode's current objective for captions, and `YOU ARE THE ENEMY'S TARGET` is a high-stakes state (the player is hunted). `SELECT MISSIONS` is a REDSEC menu prompt and noise. |
| 12 | **Subtitle row (The Handler, squad voice lines)** | (430–640, 630–651, 400–600, 24) [336, 875, 836, 905] | speaker-labelled subtitle | `THE HANDLER: …` (85 clips, e.g. `PUSHING INTEL ON ENEMY POSITION YOUR WAY`, `ANOTHER HIGH-VALUE TARGET INBOUND. DUMP 'EM.`, `CLEAN WORK. ENEMY DOWN.`), `<name>: THANK YOU!` (6), `COMMANDER: DEFEND OBJECTIVE C!` (1) | all | 3 s median | conf 0.95–0.99 on the long lines | **Medium.** The thanks after a revive confirms a squad save; the Handler lines name objective events. Overlaps the ASR transcript, but carries the speaker. Shares the bottom-centre band with the vehicle key hints, so the reader must tell `THE HANDLER:` lines from key hints. |
| 13 | **Ribbon / label words outside the vocabulary** | inside `label_box` | vocabulary gap | see [Label-box vocabulary](#label-box-vocabulary-what-the-reader-makes-of-each-word) | all | 3 s | conf 0.94–0.99 | **High value, cheapest fix.** `KILL CONFIRMED` (73 clips) is read as `KILL`, `SQUAD REVIVE` and `SQUAD DAMAGE ASSIST` as `SQUAD`, and `ENEMY SPOT` (90), `VEHICLE DAMAGE` (39), `ERASER` (21), `SPEARHEAD` (26) are dropped. |
| 14 | **Minimap location label** | (78, 656, 83, 21) [61, 911, 187, 940] | text under the minimap | place names (`DOWNTOWN` 16, `NELLBROOK` 8, `BOUTIQUE DISTRICT` 7, `OCEAN PARK` 7, `MIFUNE LANDING` 7, `AREA 22B`, `GROUND ZERO` 6), `BELOW RADAR` (23), `TRACKED` (10), `ENEMY AIR DEFENSE` (3) | all | persistent (7 s median, up to 45 s) | conf 0.93 | **Medium-low.** The place name is free caption context; `BELOW RADAR` marks an aircraft flying low, and `TRACKED` means the player is revealed (stakes). In 164 clips. Inside the `customize` template's search box, which only looks for the word CUSTOMIZE. |
| 15 | **Mode + map title (deploy screen)** | (99, 63, 213, 40) [77, 88, 244, 144] | deploy title | `CARRIER STRIKE` / `TSURU REEF: LETHAL STRIKE` (10), `BREAKTHROUGH` (7), `OBLITERATION` (4) / `TACTICAL OBLITERATION` (2), `CONQUEST` (5), `GAUNTLET` (5) / `GAUNTLET: FIGHTER SWEEP` (2), `EXTRACTION` (7), `VENDETTA` (3), `RODEO` (4), `HEIST` (3), `DEADLOCK` (2), `ESCALATION` (2), `KING OF THE HILL` (1); map subtitles `FORT LYNDON: SHATTERPOINT`, `SIEGE OF CAIRO: EXIT STRATEGY`, `EASTWOOD: HIDDEN THREAT` | deploy screen | 5 s median | conf 0.99 | **Medium-low.** Exact mode and map for captions, cheap; shows only when the clip includes a deploy screen (32 clips). The objective description below it (`SECURE LIVE EXPLOSIVES AND PLANT THEM ON M-COMS. DEFUSE ENEMY BOMBS.`, `STEAL THE CACHE AND RETURN IT TO OUR HQ.`, `ELIMINATE HOSTILE HIGH VALUE TARGETS.`) names the Gauntlet mission when the title does not. |
| 16 | **Top-right standing / round target** | (1079, 21, 89, 19) [843, 29, 974, 56] | Gauntlet standing | `#6 TO ADVANCE` (32), `#4 TO ADVANCE` (11), `#2 TO ADVANCE` (9), `1,000 TO WIN` (9), `40 TO WIN` (3), `MATCH TIME` (10, scoreboard) | Gauntlet | persistent | conf 0.93 | **Medium-low.** `#2 TO ADVANCE` is a final-round stakes marker. Inside `feed_box`; whether `feed_right_edge` drops it was not checked. |
| 17 | **Ticket / score percentages** | (775, 33, 62, 28) [605, 46, 654, 85] and (433, 33, 70, 28) | team score | `073.5%`, `070.5%` (dim leading zero), raw counts `1144`, `882` | all-out warfare | persistent | conf 0.95–0.97 | **Low-medium.** A close score late in a round is stakes; needs both sides and a trend, so it is a derived signal. |
| 18 | **Centre prompts** | (580, 428, 120, 23) [453, 594, 547, 626] | contextual prompt | `EQUIP ARMOR` (55), `RELOAD` (43), `CUT PARACHUTE` (18) / `DEPLOY PARACHUTE` (8), `EDIT LOADOUT` (10), `STEADY AIM` (8), `TAKEDOWN` (7), `3 COUNTERMEASURE` (8), `THANK YOU` (4), `LOW AMMO` (3), `SELF DESTRUCT INIT` (1), `GOING DARK` (1) | all | 3 s | conf 0.97 | **Low-medium.** `TAKEDOWN` is a melee kill's setup; `LOW AMMO` a close fight's stakes; the rest is routine. |
| 19 | **Squad-ping notifications** | in the kill-feed column (1062–1220, 138–274) | feed-like lines | `PINGED DANGER` (38), `PINGED A LOCATION` (31), `PINGED AN ENEMY SOLDIER` (23), `PINGED A MISSION OBJECT` (6), `PINGED AN ENEMY HELICOPTER` (2), `CANCELED PING` | all | 3–5 s | conf 0.9–0.99 | Low. Read by `feed_box` as feed lines unless filtered; a pinged enemy helicopter is mild setup. |
| 20 | **XP / score popups** | (1132, 493, 72, 33) and (1134, 437, 72, 32) | score popup | `+5 XP`, `+16 XP`, `+305 XP`, `+1,310 XP`, progress `1,560/2,000`; ribbon descriptions (`STOCKPILE` / `CLASS GADGET RESUPPLY RATE …`, 22 clips) | all | 3 s | conf 0.92–0.93 | Low. A big jump marks a multi-event play; inside `card_box`, parsed only on a killer card. |
| 21 | **Vehicle status readouts** | gunner station (911, 419, 78, 23); countermeasure (255, 257, 110, 22); speed (848–1007, 216) | vehicle HUD text | `AGL RDY` / `AGL RLD` / `HMG RDY` / `LMG RDY` (10 clips), `SMK WALL RDY` (7), `MINE CNTR DSBL` (2), `SPEED 89.8` (6), `THRML ON` (6), targeting pod `WHOT`, `LSS` (282 only), `2600 EST` (8, a range estimate) | vehicles | 5–6 s | conf 0.92–0.98 | Low-medium. Confirms the vehicle and seat; little stakes on its own. |
| 22 | Kill-feed column extras | `feed_box` | feed lines | REDSEC counters `10 25 4` (read `10252`, 13 clips), squad names on the deploy screen (`NATO`, `OPERATIONAL SQUADS: 8`, `MANAGE SQUAD`, 25 clips) | REDSEC, deploy | persistent | fused digits | Low. Already inside the reader's box; the counters need a per-number split to give squads/players left (endgame stakes). |
| 23 | Menus, lobby, scoreboard | full screen | screens | `BATTLE PASS` (11), `CHALLENGES` (15), `START MATCHMAKING` (4), `QUIT TO MENU` (9), `STAY WITH SQUAD?` (6), `MATCH TIME` (10), `DAILY CHALLENGE COMPLETED` | between matches | up to 45 s | conf 1.0 | **For the auto editor only:** a clip that runs into the menus or the scoreboard has a cuttable tail (17 clips show menus, 10 the scoreboard). |
| 24 | World markers, distances, nametags, compass | everywhere | scatter | `NNm` distances (single-frame clusters at the screen edges and around the crosshair), objective letters, compass degrees `330 N 30` | all | 1 s | 0.9 | None for detection; noise to filter. |

## Read today (for coverage)

| Element | Box | Reader | Clips | Note |
|---|---|---|---|---|
| Kill feed | (1022, 27, 240, 103) [798, 38, 984, 181] and rows down to y≈290 | `feed_box` | 199 clips carry `KILL` somewhere; feed rows in most | The column also carries ping notifications, the Gauntlet standing line, REDSEC counters and, on the deploy screen, the squad picker (`OPERATIONAL SQUADS`). Animal and callsign words in the column (`WILDCAT`, `BUFFALO`, `HORNET`, `GAMBIT`) are squad names (`HORNET SQUAD` is read once), not vehicles. |
| Ribbon / skull / label rows | (366, 423, 76, 19) ribbons, (362, 483, 140, 35) labels, score (500, 457, 48, 26) | `label_box` | ribbon row 99 clips, label row 80 | See the vocabulary table below. |
| Killer card | (1052, 491, 80, 34) title, (1019, 630, 94, 26) weapon class | `card_box`, gated on DAMAGE LOG | DAMAGE LOG in 59 clips | Titles `BORN WARRIOR`, `BATTLE READY`, `ENFORCER`; weapon classes `SUBMACHINE GUN`, `SNIPER RIFLE`, `ASSAULT RIFLE`. |
| PLAYER CARD / DAMAGE LOG tabs | (1078, 673, 120, 25) | templates | 25 / 21 clips by the word | |
| DEPLOY button + countdown | (1075, 660, 91, 35) `00:01`–`00:09`; `DEPLOY`, `RANDOM DEPLOY` | `deploy` template | 29 clips (countdown) | |
| CUSTOMIZE | (45, 666, 105, 20) | `customize` template | 28 clips | Its search box also contains the minimap's location label (row 14). |
| Black / fade | full frame | luma | — | 1 fps frames with mean luma ≤ 4 are tagged `black` in each clip's `frames`. |

## Label-box vocabulary: what the reader makes of each word

Every upper-case word string OCR read inside `label_box` at conf ≥ 0.8, run through `timeline.norm_label` (seen in 2+ clips; first column boxes, second clips). `norm_label` takes the longest vocabulary entry the string *starts with*, so multi-word labels collapse onto a one-word entry.

| Boxes | Clips | Label | Reader output today |
|---|---|---|---|
| 360 | 127 | KILL | `KILL` / `KILL x2` |
| 303 | 90 | ENEMY SPOT | dropped |
| 183 | 73 | KILL CONFIRMED | **`KILL`** (the confirmation of a downed enemy is lost) |
| 170 | 58 | HEADSHOT | `HEADSHOT` |
| 131 | 39 | VEHICLE DAMAGE | dropped |
| 99 | 45 | ENEMY SUPPRESSION | dropped |
| 95 | 53 | DOUBLE KILL | `DOUBLE KILL` |
| 63 / 39 | 12 / 13 | DEFENSIVE / OFFENSIVE | dropped |
| 48 | 26 | SPEARHEAD | dropped |
| 46 | 25 | SQUAD WIPE | `SQUAD WIPE` |
| 43 | 25 | LONG SHOT | `LONG SHOT` (the distance, `LONG SHOT 117M`, is dropped) |
| 43 | 8 | REVIVE | `REVIVE` |
| 40 | 21 | ERASER | dropped |
| 40 | 26 | VEHICLE DESTROYED | `VEHICLE DESTROYED` |
| 39 | 19 | SQUAD DAMAGE ASSIST | **`SQUAD`** |
| 39 / 39 / 28 | 6 / 6 / 7 | DEFENDING / CAPTURING / NEUTRALIZING | dropped |
| 36 / 25 | 18 / 2 | ASSIST CONFIRMED / ASSISTS CONFIRMED | `ASSIST` |
| 32 | 13 | SURVIVAL | dropped |
| 31 | 11 | SPAWNED ON | dropped |
| 29 | 7 | SUPPLY | dropped |
| 27 | 12 | EQUIPMENT DESTROYED | dropped |
| 24 | 10 | QUAD KILL | `QUAD KILL` |
| 24 | 9 | CHEST LOOTED | dropped |
| 22 | 11 | EXECUTIONER | dropped |
| 21 | 15 | TRIPLE KILL | `TRIPLE KILL` |
| 20 | 13 | PAYBACK | dropped |
| 20 | 11 | HEADHUNTER | `HEADHUNTER 3` |
| 19 | 9 | CALLED IN | dropped |
| 18 | 8 | SAVIOR | `SAVIOR` |
| 18 | 9 | BALLISTIC | dropped |
| 17 | 12 | RECON EXPERT | dropped (also ASSAULT / ENGINEER / SUPPORT EXPERT) |
| 16 / 15 | 8 / 6 | SQUAD SPOT ASSIST / SPOT ASSIST | `SQUAD` / dropped |
| 15 | 8 | TANK BUSTER | dropped |
| 13 | 6 | AVENGER | `AVENGER` |
| 12 | 6 | ROADMASTER | dropped |
| 12 | 7 | FLYING ACE | `FLYING ACE` |
| 12 | 4 | FIRE SUPPORT | dropped |
| 11 | 5 | CRITICAL ASSIST | dropped |
| 11 | 5 | SQUAD VEHICLE SPAWN | `SQUAD` |
| 11 | 6 | TROOPER | `TROOPER` |
| 10 | 5 | SQUAD REVIVE | **`SQUAD`** (the squad save is lost) |
| 10 | 4 | SURVIVALIST | dropped |
| 10 / 10 | 3 / 4 | SENTINEL / NEUTRALIZED | dropped |
| 9 | 5 | BLINDSIDE | dropped |
| 9 | 3 | SQUAD DRIVER ASSIST | `SQUAD` |
| 7 / 6 / 6 / 6 / 5 / 5 | 3 / 2 / 2 / 2 / 3 / 3 | CODEBREAKER / SABOTEUR / MOTORHEAD / WAYFINDER / SCAVENGER / INTERCEPTOR | dropped |
| 6 | 2 | FORCED CRASH | dropped |
| 5 | 3 | MARAUDER | `MARAUDER 5` |
| 5 | 2 | SQUAD LEADER | `SQUAD` |

Squadmate names (`WOLFRUNNER`, `HIGHFLIGHTS`, `RICKSWETT`) also land in this box: the label row names the squadmate a revive or assist was for. Vocabulary entries never seen in 282 clips: `ROADKILL` (only inside challenge text), `MULTI KILL` (challenge text only), `TOP BRASS`, `TRAPPER`.

## Modes in the corpus

From each clip's own text (`aggregate.py` `TITLE_MODES` / `FAMILY_SIGNALS`): a deploy-screen or lobby title when one is on screen, else a HUD string that in this corpus only co-occurs with one family's titles.

| Mode | Clips | Devon | Sam | Evidence |
|---|---|---|---|---|
| Carrier Strike | 10 | 5 | 5 | title; `CAPTURE MISSILE BATTERIES TO DESTROY THE ENEMY CARRIER`, `OUR CARRIER IS BREACHED` |
| Breakthrough | 7 | 2 | 5 | title |
| Obliteration (incl. Tactical) | 6 | 0 | 6 | title; `AWAITING BOMB LOCATION`, `PLANT THE BOMB ON ENEMY M-COM`, `BOMB DROPPED` |
| Conquest | 5 | 3 | 2 | title |
| Escalation | 2 | 1 | 1 | title |
| King of the Hill | 1 | 1 | 0 | title (clip 27) |
| All-out warfare, mode unnamed | 3 | 0 | 3 | `OPERATIONAL SQUADS`, `PAX ARMATA`, `NATO` deploy screen |
| Gauntlet, mission named | 23 | 9 | 14 | Extraction 7, Rodeo 4, Heist 3, Vendetta 3, Deadlock 2, Fighter Sweep 2, plain `GAUNTLET` 2 |
| Gauntlet, mission unnamed | 44 | 20 | 24 | `#6 TO ADVANCE` / `1,000 TO WIN` / mission objectives |
| REDSEC Battle Royale, titled | 13 | 11 | 2 | `BATTLE ROYALE DUOS`, `RANKED BATTLE ROYALE QUADS` |
| REDSEC Battle Royale, untitled | 54 | 33 | 21 | `SELECT MISSIONS`, `RING PREDICTION ACTIVE`, `SQUADS REMAIN`, `REDEPLOY TOWER`, `AIRDROPPING REWARDS` |
| REDSEC ruleset, BR or Gauntlet | 23 | 11 | 12 | `EQUIP ARMOR` / `ARMOR PLATE` only |
| Unknown | 91 | 64 | 27 | mid-match clips with no mode text (mean 26 s) |

So roughly 34 all-out-warfare clips, 67 Gauntlet, 67 REDSEC Battle Royale, 23 one of the two REDSEC-ruleset modes, and 91 unknown. Rush, Domination, Team/Squad Deathmatch, Strikepoint and Portal titles never appear (the string `RUSH` only occurs inside a gamertag); `SABOTAGE` appears once (clip 88) outside a title.

## Rare situations

Clip ids are the full lists from the OCR (a clip counts when one of the strings is read at conf ≥ 0.8). Vehicle seats are inferred from the key-hint strip, which is the only text a seat reliably shows.

| Situation | Clips | Evidence | Clip ids |
|---|---|---|---|
| **Jet** | 14 | `AFTERBURNER BUTTON 7` key hint (507, 626) | 126, 127, 142, 143, 144, 145, 217, 241, 245, 254, 272, 273, 280, 308 |
| Aircraft flying low (jet or heli) | 23 | `BELOW RADAR` under the minimap (120, 666) | 109, 126, 127, 128, 142, 143, 144, 145, 240, 241, 242, 245, 248, 249, 250, 254, 272, 273, 280, 282, 295, 296, 308 |
| Jet targeting pod | 1 | `WHOT`, `LSS` readouts (899, 271) | 282 |
| **Helicopter pilot** | 10 | `ASCEND` (545, 627) + `L CTRL DESCEND` (750, 611) | 4, 5, 29, 31, 73, 74, 108, 109, 110, 111 |
| Lock-on / missile warnings | 16 | `LOCKING`, `LOCKED`, `INCOMING`, `PAINTED` at (640, 546) | 4, 5, 26, 73, 86, 110, 111, 201, 202, 241, 245, 254, 272, 280, 282, 304 |
| Countermeasure prompt | 8 | `3 COUNTERMEASURE` (640, 439) | 4, 5, 73, 111, 241, 254, 273, 280 |
| **Ground vehicle driver** (tank, IFV, car, quad) | 23 | `ACCELERATE`, `BRAKE`, `BOOST`, `HORN` | 17, 18, 26, 38, 43, 54, 59, 60, 64, 68, 75, 76, 95, 146, 197, 198, 215, 224, 231, 258, 270, 283, 293 |
| **Turret seat** (tank / IFV / boat gunner) | 12 | `LOCK TURRET` (531, 675) | 46, 49, 50, 67, 84, 183, 184, 225, 239, 244, 301, 303 |
| Gunner station status | 10 | `AGL RDY`, `HMG RDY`, `LMG RDY` (948, 431) | 86, 115, 116, 117, 181, 182, 183, 184, 237, 303 |
| Vehicle smoke / mine countermeasure | 9 | `SMK WALL RDY`, `MINE CNTR DSBL` (307, 268) | 86, 115, 116, 117, 181, 182, 183, 184, 237 |
| Thermal optics | 6 | `THRML ON` (927, 210), `CHANGE VIEW MODE` | 12, 25, 31, 70, 141, 159 |
| **Boat** (inferred) | 2 | `DEPLOY RAMP` (1215, 578) with `LOCK TURRET`; the trial judged 244 a boat; `7.7M NSW RHIB` appears only in deploy lists (224, 241, 281, 283) | 225, 244 |
| Any vehicle seat | 80 | `E EXIT` + `CAMERA` key hints | (80 clips; see `aggregate.json`) |
| Spectate | 6 | `SPECTATING` + name, `REPORT PLAYER` | 65, 79, 187, 188, 189, 190 |
| Out of bounds | 5 | `RETURN TO COMBAT AREA` | 4, 26, 201, 202, 244 |
| Revived by a squadmate (named) | 6 | `GETTING REVIVED BY <name>` | 22, 48, 72, 114, 221, 279 |
| Last squad member alive | 7 | banner | 36, 64, 68, 75, 76, 126, 294 |
| Round / match result | 40 | `VICTORY`, `DEFEAT`, `QUALIFIED`, `SQUAD ELIMINATED`, `4TH PLACE`, `WINNERS` | 6, 7, 23, 28, 34, 37, 39, 41, 43, 46, 48, 49, 51, 55, 58, 63, 66, 78, 82, 83, 103, 119, 138, 140, 141, … |
| Overtime | 1 | `OVERTIME` | 7 |
| We hold all objectives | 1 | upper status row | 290 |
| Player is the target | 4 | `YOU ARE THE ENEMY'S TARGET` | 125, 179, 180, 228 |
| Second chance disabled (REDSEC) | 4 | banner | 199, 200, 253, 255 |
| Text chat open | 16 | `CHAT [H] VISIBILITY` footer, top left (78, 198) | 49, 99, 114, 118, 119, 185, 186, 187, 188, 213, 214, 269, 270, 274, 292, 294 |
| Scoreboard held | 10 | `MATCH TIME` | 6, 27, 40, 78, 79, 85, 107, 122, 277, 294 |
| Menus / lobby in the clip | 17 | `BATTLE PASS`, `START MATCHMAKING`, `QUIT TO MENU` | 6, 14, 24, 25, 32, 34, 66, 67, 78, 79, 85, 86, 89, 119, 122, 226, 232 |
| Parachute / squad insertion | 20 | `DEPLOY PARACHUTE`, `CUT PARACHUTE`, `<name> IS JUMP LEADER`, `GUIDE YOUR SQUAD TO DROP ZONE` | 16, 54, 61, 62, 65, 87, 96, 141, 159, 163, 164, 211, 212, 216, 224, 232, 255, 294, 296, 307 |
| Killer card (down with killer shown) | 59 | `DAMAGE LOG` | (59 clips) |

## Never seen

Situations or strings one would expect from Battlefield 6 for which no clip's OCR shows any text:

- **No killcam label.** No `KILLCAM`, `KILL CAM` or `KILLED BY` string anywhere; the killer card (DAMAGE LOG, 59 clips) is the only death-screen text. Whether a killcam *camera* plays without a label is imagery, left to the model pass.
- **No helicopter gunner or transport-passenger HUD text** beyond `E EXIT` / `CAMERA` / `FREE LOOK`; `THRML ON` / `CHANGE VIEW MODE` (6 clips) may be a gunner seat but nothing names it.
- **No aircraft instrument text**: no altitude, airspeed or knots readout, no `EJECT`, no `FLARES` (the prompt reads `COUNTERMEASURE`), no `MISSILE LOCK` (the warnings read `LOCKING` / `LOCKED`). `KTS100 MK8` (11 clips) is a weapon name, not knots.
- **No boat-specific HUD text** (no speed or hull readout); the two boat clips are inferred.
- **No vehicle damage-state text** (`TRACK DISABLED`, `ENGINE CRITICAL`, `TURRET DISABLED`).
- **No round-number banners** (`ROUND 1`, `FINAL ROUND`) and no `GAME STARTED`; Gauntlet rounds show the standing line and `QUALIFIED` instead.
- **No Rush, Domination, TDM, SDM, Strikepoint or Portal clip**, and no Breakthrough sector banners beyond `SECTOR SECURED` (once, misread) and `ATTACK NEXT SECTOR` / `STAND BY FOR NEXT SECTOR ATTACK` (1 clip each).
- **No REDSEC ring text** beyond `RING PREDICTION ACTIVE` (4 clips): no circle-closing countdown, no redeploy-token banner (`AWAITING REDEPLOYMENT` and `REDEPLOY TOWER` instead), no `#1 VICTORY` / `CHAMPION`.
- **Non-English HUD: not checked.** Every string quoted here is English and the stray CJK glyphs sit where icons are, but no pass looked for a clip whose whole HUD is in another language.

## Cross-check: the Gemini web-research list

[`web-research-gemini.md`](web-research-gemini.md) is unverified web research. For each string or element it names: whether the OCR corpus shows it, with clips and where. "Yes" means the exact string; "Differs" means the footage shows a different wording for the same idea.

| Research claim | In footage? | Clips | What the OCR shows |
|---|---|---|---|
| LAST SQUAD MEMBER ALIVE | Yes | 7 | centre banner row (640, 209) |
| SQUAD WIPE | Yes | 51 | banner row and label row |
| SQUAD ELIMINATED | Yes | 5 | round result banner (640, 341) |
| GAME STARTED | No | 0 | |
| RETURN TO COMBAT AREA | Yes | 5 | banner row (640, 189) |
| VICTORY / DEFEAT / DRAW | Yes / Yes / No | 17 / 3 / 0 | `VICTORY` large at (639, 360); `DEFEAT` top right (1161, 34); also `DEFEAT IS IMMINENT`, `VICTORY IS IMMINENT` |
| HOLD TO REVIVE / DRAG AND REVIVE | No | 0 | the revive prompt reads `E REVIVE` / `REVIVE` in the centre prompt row |
| WAITING FOR REVIVE | No | 0 | |
| GIVE UP / SKIP REVIVE | Differs | 56 | `SKIP (HOLD)` (690, 555) |
| CALL FOR HELP / REQUEST REVIVE | No / Yes | 0 / 58 | `REQUEST REVIVE` (449, 555) |
| OBJECTIVE CAPTURED / LOST / NEUTRALIZED | Differs | 5 / 0 / 4 | `CAPTURED` (640, 166) and in the label row, `NEUTRALIZED` label; live status `CAPTURING`, `NEUTRALIZING`, `LOSING`, `CONTESTED` |
| WE HOLD ALL OBJECTIVES | Yes | 1 | upper status row, clip 290 |
| ALL OBJECTIVES SECURED / ENEMY HOLDS ALL OBJECTIVES | No / Differs | 0 / 3 | `THE ENEMY HOLDS MORE OBJECTIVES` |
| SECTOR SECURED / SECTOR LOST / FALL BACK | 1 misread / No / No | 1 / 0 / 0 | `PECTOR SECURED`, clip 237 |
| M-COM ARMED / DEFUSED / DESTROYED | Differs | 3 / 0 / 0 | `OBJECTIVE ARMED` banner; `DEFUSE THE BOMB` objective (226); `DETONATE AN M-COM.` / `DISARM AN M-COM.` in deploy-screen mission text |
| TEAM PICKED UP A BOMB / YOU HAVE THE BOMB / BOMB DROPPED | Yes / No / Yes | 2 / 0 / 4 | also `ENEMY PICKED UP A BOMB` (3) |
| TERRITORY CAPTURED / LOST, BOUNDARY …, STALEMATE (Escalation) | No | 0 | `CAPTURE AND HOLD MORE OBJECTIVES TO TAKE TERRITORY` objective text only |
| ROUND 1/2/3, FINAL ROUND (Gauntlet) | No | 0 | Gauntlet shows `#6 TO ADVANCE`, `1,000 TO WIN`, `QUALIFIED` |
| SQUAD QUALIFIED | Differs | 5 | `QUALIFIED`, `6 TEAMS QUALIFIED` |
| CAPTURE ZONE ACTIVE / ZONE SECURED / ZONE CONTESTED (Deadlock) | Differs | 5 / 0 / 20 | `SECURE ZONES` objective, `CONTESTED` status |
| EXTRACTION DRONE INCOMING / DATA EXTRACTED | Differs | 0 / 4 | `DRONES FOR EXTRACTION.` (deploy text), `YOUR SQUAD DRIVES EXTRACTED`, `DRIVE EXTRACTED` label |
| VEHICLE CONTAINER UNLOCKED (Rodeo) | No | 0 | Rodeo clips show `SECURE A TANK` |
| THE RING IS CLOSING / CIRCLE COLLAPSING / CIRCLE CLOSED | No | 0 | `RING PREDICTION ACTIVE` (4) |
| ORDNANCE DROP INCOMING | No | 0 | `AIRDROPPING REWARDS` (9) |
| REDEPLOY TOKEN USED / AVAILABLE / DISABLED | No | 0 | `AWAITING REDEPLOYMENT` (5), `REDEPLOY TOWER` (12), `SECOND CHANCE DISABLED` (4) |
| REPAIR TOOL REQUIRED | No | 0 | |
| TRACKED | Yes | 10 | minimap label (86, 103) and (120, 666), not centre screen |
| #1 VICTORY / CHAMPION / DEFEAT (PLACED X) | No / No / Differs | 0 / 0 / 4 | `4TH PLACE`, `31ST PLACE`, `YOUR SQUAD PLACEMENT` |
| KILL, HEADSHOT, ASSIST | Yes | 199 / 66 / 85 | label row; ASSIST mostly as `SQUAD DAMAGE ASSIST`, `ASSIST CONFIRMED` |
| ASSIST CONFIRMED, KILL CONFIRMED | Yes | 20 / 88 | label row; not only Strikepoint: REDSEC and Gauntlet |
| SQUAD REVIVE, REVIVE | Yes | 8 / 96 | label row and prompts |
| AVENGER, SAVIOR | Yes | 9 / 11 | label row |
| MULTI KILL / DOUBLE KILL / TRIPLE KILL | challenge text only / Yes / Yes | 2 / 59 / 15 | ribbon row; also `QUAD KILL` (10) |
| LONG SHOT | Yes | 26 | ribbon row with the distance (`LONG SHOT 117M`) |
| ROADKILL | challenge text only | 1 | `ROADMASTER` ribbon instead (6) |
| VEHICLE DESTROYED / VEHICLE DAMAGE | Yes | 33 / 41 | label row |
| INTEL SECURED | Yes | 1 | clip 310 |
| MISSILE INTERCEPTED / OBJECTIVE DEFENDED | No | 0 | `DEFENSIVE`, `DEFENDING` labels instead |
| ERASER "UNVERIFIED" | **Refuted** | 21 | an on-screen ribbon (366, 423) |
| Mastery N on player cards | menus only | 10 | `MASTERY 15`, `MASTERY 44` in loadout/unlock screens |
| Jet: airspeed in knots, altitude/pitch ladder | No text | 0 | no readout text; imagery pending |
| Below Radar status | Yes | 23 | text label under the minimap (120, 666) |
| LOCKING / LOCKED / MISSILE LOCK / PAINTED | Yes / Yes / No / Yes | 12 / 7 / 0 / 3 | centre warning (640, 546); also `INCOMING` (29), `BLOCKED` (2) |
| Flares readiness | Differs | 8 | `3 COUNTERMEASURE` prompt |
| HOLD TO EJECT / HOLD TO EXIT | No / Differs | 0 / 80 | `E EXIT` key hint |
| Heli: collective, slip angle, radar, gunner line of sight | No text | 0 | key hints `ASCEND` / `L CTRL DESCEND` (10) are the only heli text |
| Tank: TRACK DISABLED / ENGINE CRITICAL / TURRET DISABLED | No | 0 | `SMK WALL RDY`, `MINE CNTR DSBL`, `AGL RDY` station readouts instead |
| Boat: speedometer, seat layout, hull | No text | 0 | `DEPLOY RAMP` (2) |
| Downed: bleed-out meter, nearby medic distance | distance Yes | 37 | `NEARBY MEDICS` + `015m <name>` |
| Killer card: name, title, weapon, class, damage log | Yes | 59 | `card_box` fields; `DAMAGE DEALT` panel (14) |
| Deploy: HEADQUARTERS, IN COMBAT, DEPLOY, RANDOM DEPLOY, class tabs | Yes | 5 / 10 / 85 / 8 / 28–47 | deploy screen right column (1120, 381–416), class names (347, 656) |
| Spectate overlays | Differs | 6 | `SPECTATING` + name, `REPORT PLAYER`; no roster or loadout panel text |
| Top centre: tickets, objectives, timer | Yes | 48+ | `073.5%` scores (775, 33), objective line, timers |
| REDSEC squads / players left | Yes | 13+ | fused counters `10252` in the feed column; `# OF SQUADS REMAINING` legend (4) |
| Compass top centre | Yes | 174 | (527, 6, 204, 17) |
| Kill feed top right | Yes | most | `feed_box` |
| Squad widget bottom left | Yes | 106+ | (225, 560, 128, 137), with `DOWNED` / `DEAD` words |
| **Chat bottom left, above the squad list** | **Refuted** | 16 | chat is **top left** (16, 51, 239, 157), footer `CHAT [H] VISIBILITY` at (78, 198) |
| Minimap top left (default) or bottom left | bottom left | 164 | location label under it at (78, 656) |
| Ammo / gadget bottom right | Yes | most | (970, 589, 294, 109) |
| Score popups `+100 KILL`, `+25 HEADSHOT` under the reticle | Differs | 0 | the label row shows the word and a separate number (`KILL` + `100`); XP popups `+N XP` sit right of centre (1132, 493) |
| Subtitles bottom centre with speaker names | Yes | 85+ | `THE HANDLER: …` (430–640, 630–651) |
