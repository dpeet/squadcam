# Sonnet vs local OCR + DGX vision — blinded trial, 28 hard frames (2026-10-14)

Labels were blinded and shuffled for the judge (Claude Opus, which viewed every frame with crops); unblinded here: **M1 = Sonnet unaided** (frames only), **M2 = current method** (full-frame RapidOCR + one DGX-router vision call per frame with the OCR text as a hint; lane `rg`, `rg:flash-next-gh200`), **M3 = Sonnet with the OCR hint** (same OCR text the DGX call got). The judge is a Claude model judging two Claude outputs, so a same-family bias is possible; M2's output had a different shape (raw OCR boxes + vision elements), so its blinding was partial. Frames: 28 from 13 clips (jet, heli door gunner, IFV, tank, boat, killcam, deploy, downed/revive, REDSEC/Gauntlet, chat, squad status, objective timer, dense popups, the trial's misses); no helicopter-pilot or REDSEC circle frame exists in the corpus. Cost: M2 OCR mean 1.5 s/frame (box loaded by the concurrent inventory run) + DGX median 13.3 s/frame; Sonnet ~4–5 min per 28-frame run. Frames, the manifest and the raw method outputs stayed in the session scratchpad and are not committed.

# HUD inventory method trial: judge report

Blind judgement of three methods (M1, M2, M3) that inventoried the on-screen text and HUD imagery of 28 hard Battlefield 6 frames. For each frame I read the PNG (with 3-8x crops of every small or disputed region), built my own reference list, and scored each method per element. Labels stay blinded; M2's output has a different shape (raw OCR boxes plus a separate VLM element list), and I credited it if either layer got the element right.

**Verdict in one line: M1 and M3 are close to tied overall and far ahead of M2; M3 is the best reader of exact strings in the kill feed, chat and ribbons, while M1 is the most reliable on objective counters, squad status and saying "unreadable" instead of guessing. M2's VLM layer gets the meaning of an element wrong about one time in five.**

## Scoring rules

- **C** found and correct (text as shown, meaning right). **W** found but wrong text or wrong meaning (an element that is partly right counts as W). **M** missed. **H** hallucinated (claimed, not on screen). **U** unresolved: the image cannot settle it, see the UNRESOLVED list. **-** not applicable (a hallucination row for another method).
- One row per reference element; closely related items (e.g. a weapon panel's three numbers) share a row. Trivial cosmetic items (canopy frame, held weapon model) were not scored. Each method gets one verdict per row, so the counts compare like with like.
- Case and spacing differences were ignored unless they change the string (e.g. 'Imao' vs 'lmao' counts, 'Fonzie' vs 'fonzie' would not).

## Summary

419 scored rows across 28 frames.

| Method | Correct | Wrong | Missed | Hallucinated | Unresolved | Correct share of rows |
|---|---|---|---|---|---|---|
| M1 | 359 | 22 | 22 | 0 | 14 | 86% |
| M2 | 214 | 133 | 60 | 2 | 10 | 51% |
| M3 | 362 | 24 | 13 | 0 | 18 | 86% |

Hallucinations are low for all three because invented content usually rides on a real element, which I scored W; counting those too, M2 invents content about 8 times (a 'blue 20' ticket count, 'BRIMSTONE 89 leading', a kill-feed row naming GAMBIT, an 'A 190m' marker, a '63' FPS readout, 'one member down', redfox13 'downed' twice), M1 none, and M3 three times by over-correcting OCR (see Text-exact accuracy).

### Per element kind (C / W / M / H / U)

| Kind | Rows | M1 | M2 | M3 | Best |
|---|---|---|---|---|---|
| Kill feed | 38 | 20 / 10 / 6 / 0 / 2 | 8 / 21 / 7 / 0 / 2 | 24 / 5 / 5 / 0 / 4 | M3 |
| Centre banner | 11 | 10 / 0 / 0 / 0 / 1 | 7 / 4 / 0 / 0 / 0 | 10 / 0 / 0 / 0 / 1 | M1 = M3 |
| Ribbons / popups / XP | 34 | 27 / 4 / 2 / 0 / 1 | 13 / 16 / 4 / 0 / 1 | 29 / 3 / 0 / 0 / 2 | M3 |
| Squad list + status | 30 | 25 / 1 / 1 / 0 / 3 | 8 / 20 / 2 / 0 / 0 | 24 / 3 / 0 / 0 / 3 | M1 |
| Chat | 12 | 8 / 1 / 2 / 0 / 1 | 5 / 4 / 2 / 0 / 1 | 9 / 0 / 2 / 0 / 1 | M3 |
| Objective / timer / counters | 67 | 67 / 0 / 0 / 0 / 0 | 40 / 24 / 3 / 0 / 0 | 65 / 1 / 0 / 0 / 1 | M1 |
| Vehicle instruments + warnings | 39 | 36 / 0 / 2 / 0 / 1 | 26 / 6 / 6 / 0 / 1 | 36 / 1 / 1 / 0 / 1 | M1 = M3 |
| Killer card / deploy / downed / spectate screens | 34 | 32 / 1 / 1 / 0 / 0 | 26 / 6 / 2 / 0 / 0 | 31 / 2 / 1 / 0 / 0 | M1 |
| Minimap / compass | 41 | 40 / 0 / 1 / 0 / 0 | 34 / 6 / 1 / 0 / 0 | 39 / 2 / 0 / 0 / 0 | M1 |
| Ammo / gadget | 32 | 30 / 1 / 1 / 0 / 0 | 22 / 10 / 0 / 0 / 0 | 31 / 1 / 0 / 0 / 0 | M3 |
| Other (world markers, nametags, effects) | 81 | 64 / 4 / 6 / 0 / 5 | 25 / 16 / 33 / 2 / 5 | 64 / 6 / 4 / 0 / 5 | M1 = M3 |

## Text-exact accuracy vs meaning accuracy

I split every W into a string error (wrong characters, digits or a dropped part of a string), a meaning error (right text, wrong idea of what the element is: points called damage, a squad marker called an objective, a revive read backwards), or incompleteness (listed only part of a group). Rates are over the rows each method found (C + W).

| Method | Found (C+W) | String errors | String error rate | Meaning errors | Meaning error rate | Incomplete |
|---|---|---|---|---|---|---|
| M1 | 381 | 15 | 3.9% | 6 | 1.6% | 1 |
| M2 | 347 | 56 | 16.1% | 69 | 19.9% | 8 |
| M3 | 386 | 15 | 3.9% | 6 | 1.6% | 3 |

**String accuracy.** M1 and M3 tie on count but fail differently. M3 copies names and numbers more exactly when they are legible (kill feed 24 correct vs M1's 20; 'Loo the Big', 'Hippie69961', 'RC9HD: *nice', 'Firedogb26', 'unread-thorn4' where M1 wrote 'Coo the Big', 'Hippie6961', '*noice', 'Filedogh25'), but it sometimes trusts a bad OCR read or 'corrects' a good one: '+38 XP' changed to '+39', '#6 TO ADVANCE' changed to '#8', '154/3,002', '7,247/4,220', '66 m', 'tattoojoe8222'. M1 makes more one-character slips on long names ('Greezzy', 'en-blank', 'Highlights', '1,277') but writes '[?]' or '...' instead of inventing a string when a row is illegible. M2's raw OCR is exact on clean high-contrast text (chat lines, STOCKPILE popup, Handler subtitles, mode titles) and degrades badly on small, blurred or coloured text ('BendElevator', 'Cizaly Curiains', 'MESEDEDT NISSIONR', 'INCUMING', '39973.000', '22 /712'); its VLM layer often repeats the OCR error rather than fixing it.

**Meaning accuracy.** This is the largest gap. M2's VLM layer misreads what an element is in 69 rows: every score popup becomes a 'damage number' (205, 201, 305, 150, 625, 125 x2), XP progress becomes health or team tickets, squadmate distance markers become altitude or radar range, keybind numbers become gadget counts, the squad ranking in Gauntlet/Secure Zones becomes conquest zones, the CARRIER STRIKE mode title becomes a kill-reward strike, the downed screen's damage-dealer list becomes the player's own loadout, and revives are read backwards (the reviver's squadmate called 'downed'). M1 and M3 make about six meaning errors each, mostly the same hard calls: whose orange marker a distance belongs to, which squadmate a revive ribbon names, what a kill-feed weapon icon is (both called the rocket-launcher icons in 296_44.0 a rifle, and M1 also called a grenade icon a rifle).

## Complex cases where the methods differ most

- **296_7.0 (downed screen).** On screen: Right panel lists who damaged the player: 035 Blunts Legacy, 015 JX Rewind, 012 JX Rev, with a body hit-location silhouette, faded REQUEST REVIVE / SKIP (HOLD), NEARBY MEDICS 029m Fonzie. M1: Damage received per enemy; silhouette = body diagram; medic list right. M2: Reads the damage list as the player's own loadout with ammo counts, the silhouette as remaining health, the medic list as the squad roster, misses SKIP (HOLD). M3: Death recap of damage dealers; damage silhouette; medic list right.
- **267_15.0 and 304_1.0 (revive ribbons).** On screen: SQUAD REVIVE ribbon with the revived squadmate's name (redfox13; IIKryosII) and the points, in a frame where the player is the reviver. M1: Ribbon right on 267_15.0; on 304_1.0 calls IIKryosII a victim. M2: Says redfox13 is downed and can be revived (inverts the event), calls IIKryosII the enemy just killed, and 150/125 'damage'. M3: Right on both: 'Revived squadmate redfox13', 'Name of revived squadmate'.
- **282_34.0 (jet targeting pod).** On screen: Pod overlay: WIDE 1Z, 1688 / LSS / WHOT, 28 / 125, 0, plus INCOMING and squadmate marker 4 at 670 m. M1: WIDE 1Z; range / laser spot / white-hot; marker 4 / 670 m. M2: 'WIDE 12'; 1688 = altitude, LSS = low-speed stall, WHOT = afterburner; misses the 670 m marker. M3: WIDE 1Z; laser spot search, white-hot polarity; but '470 m'.
- **301_8.0 (in-game map).** On screen: CARRIER STRIKE / TSURU REEF: LETHAL STRIKE (mode + map), legend Squad Order / Tactical Advice / Revivable Player / Location Ping / Danger Ping. M1: Mode title right; 'Longer Ping'. M2: Calls CARRIER STRIKE a kill-reward strike unlocked; HQ markers read as 'HD' pings; 'Enemy Ping'. M3: Mode title right; 'Technical Advice', 'Longer Ping'. No method read 'Danger Ping'.
- **244_17.5 (boat, XP).** On screen: '+38 XP' over '384/3,000' (sharp in a 6x crop). M1: '+39 XP'. M2: '+38 XP' (OCR right). M3: Notes the OCR said +38 and 'corrects' it to +39.
- **296_44.0 (multi-kill feed).** On screen: Five rows, every one a rocket launcher icon: kleel > yawdenaepop, kleel > Yulien, redfox13 > three victims incl. err-blank. M1: Misses killer kleel ('[?]'), writes 'en-blank', says rifle. M2: 'Rleel', no weapon named; XP '39973.000' read as health + score. M3: kleel and err-blank right, but says rifle.
- **300_27.0 (Gauntlet data drives).** On screen: Minimap with a red border and 'TRACKED' label; squad row 1 ~'Lic?c08'; nametag 'Lichs30' at right; pistol 22 /12. M1: TRACKED; squad row right; 22 /12. M2: 'RAGKED' hacked/racked zone; puts the nametag in squad row 1; '22 /712'; invents a GAMBIT kill-feed row. M3: 'RACKED' as 'stacked containers'; also puts the nametag in squad row 1; 22 /12.
- **310_16.5 and 306_39.0 (kill-feed spellings).** On screen: 'jaayparedes', 'GreazyyDonDada'; XP '1,247/4,000'. M1: 'jeayparedes', 'GreezzyDonDada', '1,277/4,000'. M2: 'jaayparedes' once but pairs it with the wrong victim, 'GreazyyDonDada' right, '7,247/4,220'. M3: 'jeayparedes', 'GreezyyDonDada', '7,247/4,220' (guessing 1,247/4,220). No method gets the XP line exactly.

Patterns behind these cases:

- M2's two layers disagree with each other and the VLM layer does not use the OCR to fix itself; where the OCR is clean (chat, subtitles, popups) M2 is as good as the others, and where an element's meaning matters it is the weakest.
- M3 behaves like a reader that sees the OCR: it recovers more exact strings than M1, but inherits or introduces OCR-shaped errors (digits in blurred numbers), and once overwrote a correct OCR read.
- M1 is the most conservative: it flags unreadable names ('[?]', '...', 'unreadable', '99.x%') rather than inventing them, which costs it misses but not hallucinations; its slips are single characters in long gamertags.
- All three miss very small text (the 'CAPTURE' label beside a distant flag, a map label 'BangerSSR68 (3/5)', chat lines cut off at the box edge) and all three misidentify weapon icons that are not rifles.

## Verdict per element kind

| Kind | Use | Why |
|---|---|---|
| Kill feed | M3, cross-checked against M1 | M3 has the most exact names and keeps rows paired; M1 is next and is honest about illegible rows. Where M1 and M3 disagree on a name, flag it rather than pick one. Neither identifies non-rifle weapon icons reliably (rocket launcher, grenade, X finish icon), so the existing icon classifier should stay. Do not use M2's VLM pairing. |
| Centre banners | M1 or M3 | Tied; M2 has the text but misreads meaning twice (out-of-bounds read as 'inside a combat zone'). |
| Ribbons / popups / XP | M3 | Best on exact numbers and medal names; M1 close. M2 calls every points value damage. |
| Squad list + status | M1 | Best on names plus status icons (down X, class icon vs downed); M3 close. M2 invents downed states and drops rows. |
| Chat | M3 (M2 raw OCR as a second source) | M3 transcribed every legible line exactly; M2's raw OCR is near-exact on chat and is a useful cross-check; M1 slipped once. |
| Objective / timer / counters | M1 | Perfect on 67 rows, including squad rankings, round counters and ticket percentages with the dim leading zero; M3 nearly as good but 'corrected' #6 to #8 and asserted decimals it could not see. |
| Vehicle instruments + warnings | M1 or M3 | Tied; M2 misreads pod readouts, seat numbers and keybinds. |
| Killer card / deploy / downed / spectate | M1 | Best on the downed screen and map overlays; M3 close; M2 misreads the damage list and mode titles. |
| Minimap / compass | M1 | Read 'TRACKED' correctly; M3 and M2 did not. |
| Ammo / gadget | M3 or M1 | Tied in practice; M2 turns keybinds into counts. |
| Other (world markers, nametags) | M1 or M3 | Tied; M2 misses about half of these. |

Combined recommendation: run M1 and M3 together and reconcile, taking M3's strings for kill feed, chat and ribbons and M1's reading for counters, squad status and screen meaning, and flagging disagreements for review; keep M2's raw OCR boxes only as positional anchors and as a second transcript for clean text, never its VLM interpretations.

## UNRESOLVED (needs a human eye)

20 rows where at least one method's claim cannot be settled from the frame (too small, blurred or occluded). What each method said is in the note.

| # | Frame | Kind | Element | M1 | M2 | M3 | What each said |
|---|---|---|---|---|---|---|---|
| 1 | 282_12.0 | squad | First squad name (faint, ~'Aion----Kyoke') | M | M | U | M1 said unreadable; M3 'Aion---Kyoki' |
| 2 | 282_39.0 | veh | Own-vehicle silhouette (missile-shaped) | U | U | U | M1 says player steers a missile; M2/M3 say own jet |
| 3 | 296_7.0 | kf | Kill feed yawdenaepop [heli] SyKoFReaKz- | C | W | U | M2 calls heli icon melee/vehicle; M3 writes 'SyKoFReaKz--' (one vs two dashes unclear) |
| 4 | 296_40.0 | other | Green hex with M at bottom centre | U | U | U | meaning unknown (parachute / ability ready / mic) |
| 5 | 296_44.0 | other | Green marker at 160 m (right) | U | U | U | squad-number marker vs objective marker unclear |
| 6 | 296_44.0 | other | Green hex at bottom centre | U | M | U | M1/M3 read it as an 'N' marker |
| 7 | 301_18.5 | obj | Ticket counters 099.?% / 094.?% (decimals illegible) | C | C | U | M1 '99.x%'; M2 '99'/'94'; M3 asserts 099.8% / 094.6% |
| 8 | 301_18.5 | kf | Kill feed WolfRunner [tank] victim 1 (~'SargPunisher', blurred) | U | W | U | M1 'SargeFurnisher'; M2 'SergioBomber'; M3 'SargeGunsher' |
| 9 | 301_18.5 | ribbon | Chip 'VEHICLE ... KILL x2' (blurred) | C | M | U | M3 'VEHICLE DAMAGE x2' |
| 10 | 303_6.0 | squad | Third squad name (~'ToniPete95', blurred) | U | W | U | M1 'TonePete95'; M2 'Tonilcte95'; M3 'ToniFote95' |
| 11 | 303_20.0 | squad | Third squad name (~'ToniPete75', blurred) | U | W | U | M1 'TonePete75'; M2 'TsriPate?'; M3 'ToniFote95' |
| 12 | 244_3.0 | banner | Out-of-bounds countdown value (~'11.2x', occluded) | U | W | U | M1/M3 '11.23'; M2 '23' as a capture timer |
| 13 | 244_17.5 | other | White '2' marker by the splash | M | U | M | M2 'impact marker'; likely squad marker 2 |
| 14 | 267_15.0 | ribbon | XP progress '1,570/2,0??' (last digits occluded) | U | U | U | M1 '2,000'; M2/M3 '2,060' |
| 15 | 267_17.5 | kf | Kill feed Beefy Curtains [X] third victim (~'XSchitolus', blurred) | U | U | U | M1 'XScrutulus'; M2 'Schtolol'; M3 'XSchulois' |
| 16 | 304_1.0 | squad | First squad name 'tattoojoe?000' (slashed zeros) | U | W | W | M1 'tattoojoe3000'; M2/M3 'tattoojoe8222' |
| 17 | 304_42.5 | other | Soldier ahead tagged '44' | U | U | U | enemy vs teammate and what 44 is are unsettled |
| 18 | 306_22.0 | kf | Victim 'silverH...6623' (partly occluded) | C | U | U | M1 'silverh...'; M2/M3 'silverH46623' |
| 19 | 300_27.0 | other | Right nametag 'Lichs30'/'Liche30' | U | U | U | spelling unresolved |
| 20 | 294_40.0 | chat | Red name '...FTW: #######' | U | U | U | M1 'NemFTW'; M2 'NoruFT'; M3 'NoruFTW' |

Elements every method found with the same text but whose meaning none could establish (scored C, listed so the owner can decide what they are): 282_12.0 'BLOCKING' banner; 282_34.0 pod readouts '28 / 125' and '0'; 282_39.0 white fill bar left of the reticle; 244_3.0 and 244_17.5 top-left '84'; 267_3.0 third top-right counter '3'; 188_20.0 / 188_42.5 hazard-striped skull marker (64 m / 75 m); 300_27.0 rows '1 KILL' / '2 Lich?30 KILL'; 306_22.0 which team the orange '221' belongs to.

Calls I made at moderate confidence (scored, but worth a second look): 282_34.0 squad marker '670 m' (not 470); 301_8.0 legend 'Danger Ping' (glyphs read 'Langer'); 303_20.0 ammo '/19' (not /14); 300_27.0 minimap 'TRACKED' (first letter faint); 244_3.0 '154/3,000' (inferred from every other frame's /3,000); 310_16.5 'jaayparedes' and 'GreazyyDonDada'; 306_39.0 '1,247/4,000'; 267_17.5 'Hippie69961'.

## Appendix: per-frame scores

| Frame | Rows | M1 C/W/M/H/U | M2 C/W/M/H/U | M3 C/W/M/H/U |
|---|---|---|---|---|
| 282_12.0 | 20 | 18 / 0 / 2 / 0 / 0 | 11 / 5 / 4 / 0 / 0 | 18 / 0 / 1 / 0 / 1 |
| 282_34.0 | 19 | 19 / 0 / 0 / 0 / 0 | 12 / 4 / 3 / 0 / 0 | 18 / 1 / 0 / 0 / 0 |
| 282_39.0 | 19 | 17 / 0 / 1 / 0 / 1 | 8 / 7 / 3 / 0 / 1 | 18 / 0 / 0 / 0 / 1 |
| 308_17.5 | 20 | 19 / 1 / 0 / 0 / 0 | 14 / 4 / 2 / 0 / 0 | 20 / 0 / 0 / 0 / 0 |
| 296_30.0 | 12 | 11 / 0 / 1 / 0 / 0 | 7 / 4 / 1 / 0 / 0 | 10 / 1 / 1 / 0 / 0 |
| 296_7.0 | 15 | 15 / 0 / 0 / 0 / 0 | 7 / 7 / 1 / 0 / 0 | 14 / 0 / 0 / 0 / 1 |
| 296_9.0 | 1 | 1 / 0 / 0 / 0 / 0 | 0 / 0 / 1 / 0 / 0 | 1 / 0 / 0 / 0 / 0 |
| 296_15.0 | 13 | 12 / 0 / 1 / 0 / 0 | 12 / 0 / 1 / 0 / 0 | 12 / 0 / 1 / 0 / 0 |
| 296_40.0 | 15 | 13 / 0 / 0 / 0 / 1 | 9 / 3 / 1 / 1 / 1 | 13 / 0 / 0 / 0 / 1 |
| 296_44.0 | 18 | 13 / 2 / 1 / 0 / 2 | 8 / 5 / 4 / 0 / 1 | 14 / 1 / 1 / 0 / 2 |
| 301_18.5 | 19 | 14 / 1 / 3 / 0 / 1 | 9 / 4 / 6 / 0 / 0 | 15 / 1 / 0 / 0 / 3 |
| 301_8.0 | 9 | 8 / 1 / 0 / 0 / 0 | 6 / 3 / 0 / 0 / 0 | 7 / 2 / 0 / 0 / 0 |
| 303_6.0 | 14 | 12 / 0 / 1 / 0 / 1 | 7 / 5 / 2 / 0 / 0 | 11 / 1 / 1 / 0 / 1 |
| 303_20.0 | 13 | 11 / 1 / 0 / 0 / 1 | 4 / 8 / 1 / 0 / 0 | 12 / 0 / 0 / 0 / 1 |
| 244_3.0 | 18 | 15 / 1 / 1 / 0 / 1 | 11 / 4 / 3 / 0 / 0 | 15 / 2 / 0 / 0 / 1 |
| 244_17.5 | 15 | 11 / 3 / 1 / 0 / 0 | 8 / 5 / 1 / 0 / 1 | 11 / 3 / 1 / 0 / 0 |
| 267_3.0 | 9 | 8 / 0 / 1 / 0 / 0 | 3 / 3 / 3 / 0 / 0 | 9 / 0 / 0 / 0 / 0 |
| 267_15.0 | 14 | 13 / 0 / 0 / 0 / 1 | 6 / 6 / 1 / 0 / 1 | 13 / 0 / 0 / 0 / 1 |
| 267_17.5 | 16 | 13 / 2 / 0 / 0 / 1 | 7 / 6 / 2 / 0 / 1 | 14 / 1 / 0 / 0 / 1 |
| 304_1.0 | 17 | 13 / 1 / 2 / 0 / 1 | 6 / 8 / 3 / 0 / 0 | 15 / 1 / 1 / 0 / 0 |
| 304_42.5 | 14 | 10 / 1 / 2 / 0 / 1 | 5 / 5 / 3 / 0 / 1 | 12 / 1 / 0 / 0 / 1 |
| 188_20.0 | 12 | 12 / 0 / 0 / 0 / 0 | 9 / 2 / 1 / 0 / 0 | 12 / 0 / 0 / 0 / 0 |
| 188_42.5 | 11 | 10 / 0 / 1 / 0 / 0 | 6 / 4 / 1 / 0 / 0 | 10 / 0 / 1 / 0 / 0 |
| 306_22.0 | 16 | 14 / 1 / 0 / 0 / 0 | 6 / 6 / 2 / 1 / 1 | 14 / 0 / 0 / 0 / 1 |
| 306_39.0 | 14 | 12 / 2 / 0 / 0 / 0 | 6 / 5 / 3 / 0 / 0 | 11 / 2 / 1 / 0 / 0 |
| 300_27.0 | 16 | 14 / 0 / 1 / 0 / 1 | 6 / 9 / 0 / 0 / 1 | 11 / 3 / 1 / 0 / 1 |
| 294_40.0 | 21 | 16 / 2 / 2 / 0 / 1 | 11 / 6 / 3 / 0 / 1 | 16 / 1 / 3 / 0 / 1 |
| 310_16.5 | 19 | 15 / 3 / 1 / 0 / 0 | 10 / 5 / 4 / 0 / 0 | 16 / 3 / 0 / 0 / 0 |

### 282_12.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 096.1% / 092.6% (dim leading zero) | C | W | C | M2 '96' and '92 6%' |
| obj | Ticket bars with padlocks | C | C | C |  |
| obj | Flag row A B (orange) C D (blue) E (neutral) | C | C | C |  |
| veh | LOCKED / 91 m lock box on enemy jet | C | C | C |  |
| other | Own missile in flight | C | M | C |  |
| veh | Centre reticle | C | C | C |  |
| veh | White flight-path arc | M | C | M |  |
| banner | BLOCKING banner with chevrons | C | C | C | meaning unsettled for all |
| veh | Jet seat icon with 2, 3 | C | C | C |  |
| other | E EXIT prompt | C | C | C |  |
| squad | Squad names WolfRunner, JollyGreenHowie, redfox13 | C | C | C |  |
| squad | First squad name (faint, ~'Aion----Kyoke') | M | M | U | M1 said unreadable; M3 'Aion---Kyoki' |
| squad | Squad numbers 4/3/1/2 and status (all alive) | C | W | C | M2 claims one member down/empty bar |
| map | Minimap 'Tsuru Gate', M key, A/C markers | C | C | C |  |
| other | Squadmate marker 1 at 370 m | C | W | C | M2 calls 370m the jet altitude |
| ammo | Flare gadget on key 3 | C | W | C | M2 'flare count 3' |
| ammo | Weapon panel 0 /0, key 2, 1/1 | C | W | C | M2 'missile count 2' |
| veh | Right-edge vehicle status icon stack | C | C | C |  |
| other | World objective marker A on terrain | C | M | C |  |
| veh | Bottom segmented throttle strip | C | M | C |  |

### 282_34.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 095.0% / 091.2% | C | C | C |  |
| obj | Ticket bars | C | M | C |  |
| obj | Flag row B (orange) C D (blue); A off-bar as world marker | C | W | C | M2 'A-D', calls C/D contested/neutral |
| other | World objective marker A | C | C | C |  |
| kf | Kill feed Aion--Kyoki [SMG] CalculatedRisk6 | C | C | C |  |
| veh | Pod 'WIDE 1Z' | C | W | C | M2 'WIDE 12' |
| veh | Pod '1688 LSS WHOT' | C | W | C | M2 reads altitude / low-speed stall / afterburner |
| veh | Pod '28 / 125' and '0' | C | C | C | meaning unsettled for all |
| veh | Targeting-pod reticle | C | C | C |  |
| banner | INCOMING banner | C | C | C |  |
| veh | Orange incoming-missile trace | C | M | C |  |
| map | Minimap 'BELOW RADAR', M key | C | C | C |  |
| squad | Squad 4 names (Aion--Kyoki, WolfRunner, JollyGreenHowie, redfox13) | C | C | C |  |
| other | Squadmate marker 4 at 670 m | C | M | W | M3 '470 m'; image reads 670 (moderate confidence) |
| veh | Jet seat icon 2, 3 | C | W | C | M2 says seats 2,3,4 |
| other | E EXIT prompt | C | C | C |  |
| ammo | Weapon name AGM-2000H/K | C | C | C |  |
| ammo | Weapon panel 1 /1, key 1; gadget key 3 greyed | C | C | C |  |
| veh | Right-edge status icons | C | C | C |  |

### 282_39.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 094.7% / 091.2% (enemy flashing) | C | W | C | M2 '91.2%' drops leading digit (minor) |
| obj | Ticket bars | C | C | C |  |
| obj | Flag row A (neutral) B (orange) C D (blue) E (neutral) | C | C | C |  |
| map | Heading tape 180 210 24 [323] 300 330 | C | C | C |  |
| veh | Small white fill bar left of reticle | C | C | C | meaning unsettled (fuel / lock progress / throttle) |
| veh | Circular reticle with diamond target marker | C | C | C |  |
| banner | INCOMING banner | C | W | C | M2 text 'INCUMING' |
| veh | White lock box overlaying banner | C | M | C |  |
| other | Enemy jet with red star at right | C | M | C |  |
| veh | Red incoming-missile trace | C | M | C |  |
| veh | Own-vehicle silhouette (missile-shaped) | U | U | U | M1 says player steers a missile; M2/M3 say own jet |
| other | E EXIT prompt | C | C | C |  |
| other | Squadmate marker 1 at 1,050 m | C | W | C | M2 calls it radar range scale |
| other | Squadmate marker 4 at 400 m | C | W | C | M2 calls it altitude |
| map | Minimap 'BELOW RADAR' with E, D markers | C | C | C |  |
| squad | Squad 4 names | C | W | C | M2 'TAon - Kyoki / BendElevator' |
| ammo | Weapon panel 0 /1, key 1, 1/0 | C | W | C | M2 '1/9', 'missile count 1' |
| ammo | Flare gadget key 3 | M | W | C |  |
| veh | Right-edge status icons | C | C | C |  |

### 308_17.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 231 / 439 | C | C | C | M2 raw '[231' but VLM fine |
| obj | Ticket bars | C | C | C |  |
| obj | Flag row A-I (F orange, G neutral, rest blue/grey) | C | C | C |  |
| kf | Kill feed WolfRunner [jet] IRONCL4D17 (WolfRunner is the player) | W | W | C | M1 and M2 call WolfRunner a squadmate |
| ribbon | FLYING ACE ribbon with medal | C | C | C |  |
| ribbon | Skull+gear icons with 205 points | C | W | C | M2 VLM calls 205 a speed/altitude readout |
| ribbon | Chips VEHICLE DAMAGE / KILL / VEHICLE DESTROYED | C | C | C |  |
| ribbon | +206 XP and 852/3,000 | C | C | C |  |
| other | Steam toast 'One of your Favorites, StormierCoast55, is online' | C | C | C |  |
| veh | Cockpit HUD (reticle, ladders) | C | C | C |  |
| veh | MFD 'HW LVL SELECT ... ASSIST OFF' | C | W | C | M2 only 'ASSIST OFF' |
| veh | Prompts AFTERBURNER BUTTON 7 / BUTTON 12 CAMERA / FREE LOOK / EXIT | C | C | C |  |
| veh | Seat icon 1 | C | C | C |  |
| map | Minimap 'BELOW RADAR', BUTTON 10, A/B markers | C | C | C |  |
| other | World objective marker F | C | M | C |  |
| squad | Squad NikeOnMyFeet23- / Bballnoe09 / UrbanMex / WolfRunner | C | C | C |  |
| other | UrbanMex in-world nametag | C | C | C |  |
| ammo | BT5 BT3 BT4 and 2/0 | C | C | C |  |
| ammo | Infinity ammo icon | C | W | C | M2 OCR '8', no VLM entry |
| other | Burning wreck smoke | C | M | C |  |

### 296_30.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 150 S 210 240 W | C | C | C |  |
| obj | Score bar with crown + 3 and orange bomb icon | C | W | C | M2 reads 'blue 20 vs red 3' (no 20 on screen) |
| obj | Objective text RETRIEVE THE BOMB | C | C | C |  |
| obj | Orange bomb objective marker in world | C | C | C |  |
| other | Squadmate marker 3 at 750 m | C | W | W | M2/M3 call it a capture/objective marker |
| other | Green wrench (repair) marker ~430 m | M | W | M | M2 found it as '440 m' 'circle with X' objective |
| obj | Objective E marker (orange) | C | C | C |  |
| map | Minimap 'ENEMY AIR DEFENSE', M key | C | C | C |  |
| squad | Squad jaredjordan / Fonzie / MommyMoth (X, down) / redfox13 | C | W | C | M2 'MammyMoth' |
| veh | Heli seat icon 2 + E EXIT | C | C | C |  |
| ammo | Minigun with infinity ammo | C | C | C |  |
| veh | Right-edge status icons | C | M | C |  |

### 296_7.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 150 S 210 240 | C | C | C |  |
| obj | Score bar (crown 3, bomb icon) | C | C | C | M3 echoes OCR '13' in text but states 3 |
| obj | RETRIEVE THE BOMB | C | C | C |  |
| kf | Kill feed yawdenaepop [heli] SyKoFReaKz- | C | W | U | M2 calls heli icon melee/vehicle; M3 writes 'SyKoFReaKz--' (one vs two dashes unclear) |
| kf | Kill feed Blunts Legacy [rifle] redfox13 (player killed) | C | W | C | M2 'BluntsiLegacy' |
| screen | Damage-dealer list 035 Blunts Legacy / 015 JX Rewind / 012 JX Rev | C | W | C | M2 reads it as own loadout with ammo counts |
| screen | Body hit-location silhouette | C | W | C | M2 calls it remaining health |
| screen | F PLAYER CARD | C | C | C |  |
| screen | REQUEST REVIVE prompt (faded) | C | C | C |  |
| screen | SKIP (HOLD) prompt (faded) | C | M | C |  |
| screen | NEARBY MEDICS header | C | C | C |  |
| screen | Medic list 029m Fonzie / 000m - | C | W | C | M2 calls it squad roster |
| other | Orange medic-cross marker 26 m | C | W | C | M2 '24m', downed teammate |
| other | Orange diamond marker at left edge | C | W | C | M2 calls it a minimap cluster |
| obj | Objective E marker | C | C | C |  |

### 296_9.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| other | No HUD; tracer streak at left | C | M | C | M2 returned an empty record (no state); screen state killcam (M1) vs death transition (M3) unsettled |

### 296_15.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| screen | OBLITERATION / RAILWAY TO GOLMUD: OUTPOST ARDANIS | C | C | C |  |
| screen | PAX ARMATA / OPERATIONAL SQUADS: 8 | C | C | C |  |
| screen | MANAGE SQUAD [T] | C | C | C |  |
| screen | ZOOM / PAN / RESET CAMERA | C | C | C |  |
| obj | Score bar 3 + RETRIEVE THE BOMB | C | C | C |  |
| screen | Tactical deploy map (blue/orange zones, HQ nodes, objectives) | C | C | C |  |
| screen | Spawn-grid icons at left | C | C | C |  |
| screen | Map label 'BangerSSR68 (3/5)' (vehicle with 3 of 5 seats) | M | M | M |  |
| screen | 168% zoom | C | C | C |  |
| screen | UH-79 / IN COMBAT spawn preview | C | C | C |  |
| screen | X CUSTOMIZE | C | C | C |  |
| screen | ENGINEER / Combat Engineer + loadout icons | C | C | C |  |
| screen | Deploy timer 00:02 | C | C | C |  |

### 296_40.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape N 30 60 E | C | C | C |  |
| obj | Score bar 3 + RETRIEVE THE BOMB | C | C | C |  |
| obj | INTERCEPT marker on bomb-carrier vehicle at 34 m | C | W | C | M2 '94m' |
| other | Squadmate marker 3 at 490 m | C | M | C |  |
| other | Green wrench marker 190 m at right edge | C | C | C |  |
| other | Objective 'A 190m' green capture marker | - | H | - | M2 invents an A marker at 190 m |
| obj | Orange E objective marker in world (left of centre) | C | W | C | M2 calls it a revive prompt beside MommyMoth |
| other | C CUT PARACHUTE prompt + hands on risers | C | C | C |  |
| other | Green hex with M at bottom centre | U | U | U | meaning unknown (parachute / ability ready / mic) |
| map | Minimap 'ENEMY AIR DEFENSE' with C, F, E | C | C | C |  |
| squad | Squad jaredjordan / Fonzie / MommyMoth (X) / redfox13 | C | C | C |  |
| ammo | Primary 37 /185 | C | C | C |  |
| ammo | Faint RPG-7V2 gadget label | C | W | C | M2 says the 37/185 weapon is the RPG-7V2 |
| ammo | Secondary 21/42 | C | C | C |  |
| ammo | Gadget row counts 3 / 1 / inf, keys 3 4 X 2, grenade G 1 | C | C | C |  |

### 296_44.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 30 60 E 120 | C | W | C | M2 '38' |
| obj | Score bar 3 + RETRIEVE THE BOMB (partly hidden) | C | C | C |  |
| kf | Kill feed killer 'kleel' (orange, lines 1-2) | M | W | C | M1 '[?]'; M2 'Rleel' |
| kf | Kill feed victims yawdenaepop, Yulien | C | C | C |  |
| kf | Kill feed redfox13 x3 with victims (forerstorhan?, err-blank, 5386?) | W | C | C | M1 'en-blank'; 3rd/5th victim spellings unresolved |
| kf | Kill feed weapon icon (all five rows are a rocket launcher) | W | M | W | M1 and M3 say rifle; M2 names no weapon |
| banner | BOMB DROPPED | C | C | C |  |
| ribbon | Score 201 | C | W | C | M2 calls it a damage number |
| ribbon | DOUBLE KILL + SPAWNED ON / KILL x2 chips | C | C | C |  |
| ribbon | XP progress 399/3,000 | C | W | C | M2 '39973.000' read as health + score |
| other | Green marker at 160 m (right) | U | U | U | squad-number marker vs objective marker unclear |
| obj | Orange E objective marker | C | C | C |  |
| other | Green hex at bottom centre | U | M | U | M1/M3 read it as an 'N' marker |
| other | Orange X marker at left | C | M | M |  |
| other | Explosion and debris | C | M | C |  |
| squad | Squad 4 rows, all alive | C | W | C | M2 lists only redfox13 |
| map | Minimap 'ENEMY AIR DEFENSE' | C | C | C |  |
| ammo | 37 /185, 21/42, gadgets 2 4 X 3, grenade G 1 | C | C | C |  |

### 301_18.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 099.?% / 094.?% (decimals illegible) | C | C | U | M1 '99.x%'; M2 '99'/'94'; M3 asserts 099.8% / 094.6% |
| obj | Ticket bars | C | M | C |  |
| obj | Flag row A (grey) B (blue) C (orange) D E (blue) | C | C | C |  |
| map | Faint heading tape | M | M | C |  |
| kf | Kill feed WolfRunner [tank] victim 1 (~'SargPunisher', blurred) | U | W | U | M1 'SargeFurnisher'; M2 'SergioBomber'; M3 'SargeGunsher' |
| kf | Kill feed WolfRunner [tank] Firedogb26 | W | W | C | M1 'Filedogh25'; M2 'FireDogb26'; M3 text 'Flredogb26' corrected to Firedogb26 |
| ribbon | DOUBLE KILL + skulls, 305 | C | W | C | M2 calls 305 damage dealt |
| ribbon | Chip 'VEHICLE ... KILL x2' (blurred) | C | M | U | M3 'VEHICLE DAMAGE x2' |
| ribbon | Chip VEHICLE DESTROYED | C | C | C |  |
| veh | SYSTEMS UPGRADE notice | C | C | C |  |
| veh | Prompts CRAWL L CTRL / LOCK TURRET V / C CAMERA / E EXIT | C | C | C |  |
| veh | Seat icon 2 + reticle | C | C | C |  |
| veh | Own vehicle is the radar-dome anti-air tank (third person) | C | M | W | M3 calls it an IFV and the AA vehicle 'on the road ahead' |
| ammo | Cannon infinity, 2/2, gadget key 3 | C | W | C | M2 'gadget count 3' |
| squad | Faint squad list ending WolfRunner | C | C | C |  |
| map | Minimap 'ENEMY AIR DEFENSE', M | C | C | C |  |
| other | White X marker at left | M | C | C |  |
| other | Blue objective A marker in world | M | M | C |  |
| other | Burning boat at right | C | M | C |  |

### 301_8.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Ticket counters 099.0% / 095.8% | C | C | C |  |
| obj | Ticket bars + flag row A (grey) B (blue) C (grey) D E (blue) | C | C | C |  |
| screen | CARRIER STRIKE / TSURU REEF: LETHAL STRIKE (mode + map title) | C | W | C | M2 calls it a kill-reward strike unlocked |
| screen | Map controls ZOOM / PAN / Q PING / T CLEAR PING / R RESET ZOOM / M CLOSE MAP | C | C | C |  |
| screen | Tactical map overlay with sectors and carrier | C | C | C |  |
| screen | HQ markers (carrier top right, red bottom) | C | W | C | M2 reads them as 'HD' pings |
| screen | 175% zoom | C | C | C |  |
| screen | Legend Squad Order / Tactical Advice / Revivable Player / Location Ping | C | C | W | M3 'Technical Advice' |
| screen | Legend 'Danger Ping' (red pin) | W | W | W | M1/M3 'Longer Ping', M2 'Enemy Ping' (image reads Danger, moderate confidence) |

### 303_6.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 210 240 | C | W | C | M2 calls 210 a distance |
| obj | Friendly count 98 + red-dominant bar | C | C | C |  |
| obj | Top flags A, B (orange, enemy-held) | C | W | C | M2 'contested/neutral' |
| other | World markers A (left), B (centre), blue A | C | C | W | M3 lists only one A |
| kf | Kill feed killer (orange, blurred ~'Am...r400') | M | M | M | M1 '[?]', M3 'XXXX': honest misses |
| kf | Kill feed victim Younggg_Jedi_III with rifle | C | W | C | M2 'YoungJedi_III' |
| squad | Squad CALLESS8113 / Younggg_Jedi_III (X dead) / redfox13 | C | W | C | M2 'Young Jedi III', no dead status |
| squad | Third squad name (~'ToniPete95', blurred) | U | W | U | M1 'TonePete95'; M2 'Tonilcte95'; M3 'ToniFote95' |
| veh | FIELD MAINTENANCE notice | C | C | C |  |
| veh | BOOST (greyed) / CRAWL L CTRL / LOCK TURRET V / C CAMERA / E EXIT | C | C | C |  |
| veh | Seat icon 1 (driver) | C | C | C |  |
| ammo | Main gun 1 /18, slot 4, infinity, gadget 3, key 2 | C | C | C |  |
| map | Minimap with A/B edge markers, M | C | C | C |  |
| other | Burning friendly vehicle at left | C | M | C |  |

### 303_20.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape S 210 240 W 300 | C | W | C | M2 '308' |
| obj | Count 98, red bar, flags A B (enemy) | C | W | C | M2 calls A/B contested |
| kf | Kill feed AnyError [tank] victim (~'mystic-faver6', blurred) | C | W | C | victim spelling unresolved; M2 no weapon icon and 'involic-faver6' |
| obj | DESTROY marker on objective B at 55 m | C | W | C | M2 '56m', calls it a lock-on on an enemy vehicle |
| obj | World objective A marker at left | C | C | C |  |
| other | Squadmate marker 2 at 14 m | C | M | C |  |
| veh | FIELD MAINTENANCE | C | C | C |  |
| veh | BOOST / CRAWL L CTRL / LOCK TURRET V / C CAMERA / E EXIT | C | W | C | M2 'LOOK TURRET' |
| veh | Seat icon 1 (driver) | C | W | C | M2 calls seat 1 turret/commander |
| ammo | Main gun 0 /19, slot 4, infinity, gadget 3 | W | C | C | M1 '0 /14' (image reads /19, moderate confidence) |
| squad | Squad CALLESS8113 / Younggg... / third name / redfox13 | C | W | C | M2 'Younge', 'TsriPate?' |
| squad | Third squad name (~'ToniPete75', blurred) | U | W | U |  |
| map | Minimap with A/B | C | C | C |  |

### 244_3.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| other | Top-left '84' readout | C | C | C | meaning unsettled (overlay counter) |
| map | Heading tape S 210 240 W | C | C | C |  |
| obj | Count 166 + red bar with shield | C | C | C |  |
| obj | Flags A (orange) B (grey-blue) | C | C | C |  |
| banner | Out-of-bounds warning '[RETURN TO] COMBAT AREA' with hazard stripes | C | W | C | M2 says the player is inside an active combat zone |
| banner | Out-of-bounds countdown value (~'11.2x', occluded) | U | W | U | M1/M3 '11.23'; M2 '23' as a capture timer |
| other | World markers A, B with tiny 'CAPTURE' label | W | C | W | all miss 'CAPTURE'; M1/M3 list only A |
| other | Friendly nametag 'AndyLongArms75' | C | M | C |  |
| other | Squadmate marker 2 at left | C | M | C |  |
| veh | Boat reticle | M | C | C |  |
| ribbon | +122 XP / 154/3,000 | C | W | W | M2 '154/3.002', M3 '154/3,002' (3,000 matches every other frame) |
| veh | DEPLOY RAMP | C | C | C |  |
| veh | CRAWL L CTRL / LOCK TURRET V / C CAMERA / E EXIT + seat 2 | C | C | C |  |
| ammo | 12 /inf, 2/2, keys 3 4 2 | C | C | C |  |
| squad | Squad AndyLongArms / Highflights / redfox13 / WolfRunner | C | C | C |  |
| squad | Squad status (all alive; triangle is a class icon) | C | W | C | M2 calls redfox13's triangle a downed/warning status |
| map | Minimap with A, HQ markers, M | C | C | C |  |
| other | White smoke/spray at right | C | M | C |  |

### 244_17.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| other | Top-left '84' | C | C | C |  |
| map | Heading tape E 120 150 S 210 | C | C | W | M3 only '120 150' |
| obj | Count 162, red bar, flags A (orange) B (blue) | C | C | C |  |
| ribbon | VEHICLE DAMAGE x2 + 115 | C | W | C | M2 calls 115 own hull health |
| ribbon | +38 XP | W | C | W | M1 '+39'; M3 'corrects' the right OCR to +39 |
| ribbon | 384/3,000 | C | C | C |  |
| other | Distant OFFENSE label, AndyLongArms75 tag, 280 m | C | W | C | M2 only '280 m' as an objective |
| other | Orange bracketed marker 120 M (enemy-coloured) | W | W | W | all attach 120 M to the squad list |
| other | Orange pillar marker 270 M | C | W | C | M2 calls it an objective waypoint |
| other | White '2' marker by the splash | M | U | M | M2 'impact marker'; likely squad marker 2 |
| squad | Squad Highflights / redfox13 / WolfRunner (top row unreadable) | W | W | C | M1 'Highlights'; M2 lists only two |
| veh | DEPLOY RAMP, CRAWL/LOCK TURRET/CAMERA/EXIT, seat 2 | C | C | C |  |
| ammo | 07 /inf, 2/2, keys 3 4 2 | C | C | C |  |
| map | Minimap with A and HQ markers | C | C | C |  |
| other | Explosions on enemy boat | C | M | C |  |

### 267_3.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | 'M SELECT MISSIONS 00' prompt | C | W | C | M2 text garbled 'MESEDEDT MISSIONS OU' |
| obj | Top-right counters 16 (squads) / 49 (players) / 3 | C | W | C | M2 calls them ticket and ammo totals; third value's meaning unsettled |
| banner | Green '[name] OWNED' banner | C | W | C | M2 'UWNED'; the name is unreadable in the frame |
| kf | Faint kill-feed line ending '...et13' at right | M | M | C |  |
| other | Purple arc streak | C | M | C |  |
| other | Scoped optic | C | M | C |  |
| map | Minimap 'RADAR SITE' | C | C | C |  |
| squad | Squad list (names unreadable, coloured bars) | C | C | C |  |
| ammo | Weapon/gadget panel (blurred) | C | C | C |  |

### 267_15.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape W 300 330 N + red objective diamond | C | W | C | M2 '338' |
| obj | M SELECT MISSIONS 00:35 | C | C | C |  |
| obj | Top-right counters 16 / 46 / 3 | C | W | C | M2 drops the 3 |
| kf | Kill feed Beefy Curtains [rifle] GhostShark | C | W | C | M2 'Cizaly Curiains' |
| ribbon | SQUAD REVIVE ribbon: player revived redfox13, 150 points | C | W | C | M2 says redfox13 is downed and can be revived; 150 as damage |
| ribbon | +750 XP | C | C | C |  |
| ribbon | XP progress '1,570/2,0??' (last digits occluded) | U | U | U | M1 '2,000'; M2/M3 '2,060' |
| other | Markers 8 m (yellow, left), 5 m (green, right), 72 m | C | C | C |  |
| other | Scope on burning enemy, purple arc | C | C | C |  |
| squad | Squad Mason Moose / Beefy Curtains / redfox13 / WolfRunner (player) | C | W | C | M2 calls redfox13 downed |
| map | Minimap 'RADAR SITE', M | C | C | C |  |
| ammo | SCW-10, 16 /210, 6/70 | C | W | C | M2 '170' secondary pool |
| ammo | Gadget slots 6 3 4 with counts, G 1, T, B | C | C | C |  |
| other | Mic/voice icon bottom centre | C | M | C |  |

### 267_17.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| obj | Top-right counters 15 / 44 / 4 | C | W | C | M2 reads two team tickets 'losing 15 to 44' |
| kf | Kill feed Beefy Curtains [rifle] GhostShark | C | C | C |  |
| kf | Kill feed WolfRunner (player) [rifle] Hippie69961 | W | W | C | M1 'Hippie6961'; M2 'WolfRlnnen'/'Hlppie69961' |
| kf | Kill feed Beefy Curtains [X] third victim (~'XSchitolus', blurred) | U | U | U | M1 'XScrutulus'; M2 'Schtolol'; M3 'XSchulois' |
| kf | Kill feed Beefy Curtains [X] GhostShark (X finish icon) | C | W | W | only M1 notes the X icon in place of a weapon |
| banner | SQUAD WIPE banner | C | C | C |  |
| ribbon | ERASER medal + skull row + 625 + victim Hippie69961 | W | W | C | M1 victim 'Hippie6961'; M2 reads ERASER as a weapon and 625 as damage |
| ribbon | Chips SQUAD WIPE / KILL CONFIRMED / ASSIST CONFIRMED | C | W | C | M2 'SQUAD WIPE CONFIRMED' |
| other | Nametag redfox13 (squadmate) | C | W | C | M2 calls it an enemy tag |
| other | Nametag Beefy Curtains | C | C | C |  |
| ribbon | STOCKPILE upgrade popup with full text | C | C | C |  |
| other | 62 m marker | C | C | C |  |
| other | Purple hit arc | C | M | C |  |
| squad | Faded squad list (Mason Moose ... WolfRunner) | C | M | C |  |
| map | Minimap 'RADAR SITE' | C | C | C |  |
| ammo | 26 /189, 6/70, gadgets 6 3 4 | C | C | C |  |

### 304_1.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape S 210 240 W | C | C | C |  |
| obj | SECURE ZONES 4:19 | C | C | C |  |
| obj | Squad ranking #6 TO ADVANCE: 4 SURGE 16 / 5 BRIMSTONE 7 (own, green) / 6 LEVIATHAN 3 | C | W | C | M2 reads squads as conquest zones |
| kf | Two top kill-feed rows (orange, blurred) | M | M | M |  |
| kf | redfox13 [X] hellosdemios / Pinged a downed friendly / [X] tallyfi94 (redfox13 is the player) | C | W | C | M2 calls redfox13 a teammate |
| obj | Tasks '1 YOUR SQUAD ZONE CONTROL' / '1 REVIVE' | C | W | C | M2 says a revive action is available |
| ribbon | SQUAD REVIVE / KILL CONFIRMED chips + 125 | C | W | C | M2 calls 125 damage |
| ribbon | Revive icon with IIKryosII (squadmate the player revived) | W | W | C | M1 and M2 call IIKryosII a victim |
| ribbon | XP 387/3,000 | C | W | C | M2 calls it team ticket progress |
| other | Locked-zone marker 75 m on the wall | M | M | C |  |
| other | Pink markers 182 m / 138 m at right | C | M | C |  |
| other | Green marker 4 m | C | C | C |  |
| other | Subtitle 'The Handler: Teammate is locking down a critical location. Keep an eye on it.' | C | C | C |  |
| squad | Squad Itzgreenbros / IIKryosII / redfox13 | C | W | C | M2 'Itzgrescbroa' |
| squad | First squad name 'tattoojoe?000' (slashed zeros) | U | W | W | M1 'tattoojoe3000'; M2/M3 'tattoojoe8222' |
| ammo | SCW-10, 26 /119, 21/42, gadgets 3 4 X 2 | C | C | C |  |
| other | World text ENKARE (billboard, not HUD) | C | C | C |  |

### 304_42.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape S 210 240 W | C | C | C |  |
| obj | SECURE ZONES 03:37 + zone icon | C | C | C |  |
| obj | '#6 TO ADVANCE' header | C | W | W | M2 '#B'; M3 'corrects' it to '#8' |
| obj | Ranking 3 SURGE 29 / 4 BRIMSTONE (own, score occluded) / 5 APOCALYPSE 25 | C | W | C | M2 invents BRIMSTONE 89 'leading' |
| obj | CONTESTED with capture bar | C | C | C |  |
| obj | Red enemy name under CONTESTED (~'...JR68') | C | W | C | M2 calls it a zone label |
| kf | Faint kill-feed rows at right | C | M | C |  |
| ribbon | Faint zone-control chips at right | M | M | C |  |
| ribbon | Faint XP readout '/3,000' | M | M | C |  |
| other | Soldier ahead tagged '44' | U | U | U | enemy vs teammate and what 44 is are unsettled |
| other | Green marker 13 m | W | C | C | M1 '10 m' |
| squad | Squad list (blurred) ending redfox13 | C | W | C | M2 'sryeoll' |
| ammo | 24 in magazine, faint 21/42 secondary, gadgets 3 4 X 2 | C | W | C | M2 reads 21 as primary reserve |
| other | Red-dot/LMG optic | C | C | C |  |

### 188_20.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| chat | Squad chat history (6 lines incl. 'Abstrakter-Bash: ^^') | C | C | C |  |
| chat | Chat input '[SQUAD] glitch death, last team cant find' (typing) | C | C | C |  |
| map | Heading tape 120 150 S 210 240 | C | C | C |  |
| screen | AWAITING REDEPLOYMENT banner | C | C | C |  |
| obj | Top-right squads-remaining 002 + hidden player count | C | W | C | M2 calls it a ticket count |
| screen | Hazard-striped skull marker 64 m | C | C | C | meaning unsettled (death location vs spectate target) |
| screen | SPECTATING w3bpkgspq092 | C | C | C |  |
| screen | R REPORT PLAYER | C | C | C |  |
| map | Minimap 'RIVERSIDE PARK' with ring, M | C | C | C |  |
| squad | Squad Abstrakter-Bash / w3bpkgspq092 / redfox13 with eye icons | C | W | C | M2 VLM 'Abatraktar-Baah' and invents alive/downed colour coding |
| ammo | Greyed empty weapon panel + right icons | C | C | C |  |
| other | Red ember overlay | C | M | C |  |

### 188_42.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| chat | Squad chat 7 legible lines incl. 'Abstrakter-Bash: can we win this now ? ^^' | C | W | C | M2 drops 'ammo?' and '^^' lines |
| chat | 8th chat line cut off at the box bottom | M | M | M |  |
| chat | Empty [SQUAD] input | C | C | C |  |
| map | Heading tape 120 150 S 210 240 | C | W | C | M2 reads the compass as team ticket counters |
| screen | AWAITING REDEPLOYMENT | C | C | C |  |
| screen | VICTORY with laurel crest + frame brackets | C | C | C |  |
| obj | Top-right counter 001 | C | W | C | M2 'tickets/respawns or kill counter' |
| screen | Skull marker 75 m | C | C | C | meaning unsettled |
| screen | SPECTATING w3bpkgspq092 + R REPORT PLAYER | C | C | C |  |
| squad | Squad Abstrakter-Bash / w3bpkgspq092 / redfox13 | C | W | C | M2 'Abatrekter-Beah' |
| map | Minimap 'RIVERSIDE PARK' | C | C | C |  |

### 306_22.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 30 N 30 60 E | C | C | C |  |
| obj | Count 221 (orange box) with orange/blue bars and shield | C | C | C | which team 221 belongs to is unsettled |
| other | Top-left small icon (no number) | - | H | - | M2 invents a '63' FPS readout |
| kf | Kill-feed killers Laperdy, Maverick5389, nckid_111, jalolo77 x2 | C | C | C |  |
| kf | Kill-feed pairing killer -> victim per row | C | W | C | M2 gives a flat list of names |
| kf | Victim 'silverH...6623' (partly occluded) | C | U | U | M1 'silverh...'; M2/M3 'silverH46623' |
| kf | jalolo77 [squad-wipe icon] LEVIATHAN SQUAD | C | W | C | M2 calls it a squad tag |
| obj | Objective B (blue) world marker, A marker at right | C | W | C | M2 calls A neutral/contested |
| other | Green squad marker 4 at 27 m | W | W | C | M1 ties 27 m to B; M2 calls it a capture marker |
| other | Green squad marker 1 at 3 m | C | W | C | M2 calls it a ping/objective |
| other | Blue heartbeat revive marker at left | C | M | C |  |
| ribbon | XP 883/4,000 | C | W | C | M2 calls it player health/armor |
| ammo | POWERPULSE label, 22 /186, 21/42, gadgets 3 4 X 2, G 3 | C | C | C |  |
| squad | Squad Laperdy / nckid_111 / jalolo77 / redfox13 | C | C | C |  |
| map | Minimap 'Summit Center', M | C | C | C |  |
| other | Burning debris top left | C | M | C |  |

### 306_39.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 60 E 120 150 S | C | C | C |  |
| obj | Count 216, bars, flags A B | C | C | C |  |
| kf | Kill feed 5 rows: frUEGOD3434>B4tCrAzy, Maverick5389>ManaHoarder33, >nckid_111, >SPRITE292, redfox13>Maverick5389 | C | W | C | M2 flat list with 'trUEGOD3434'/'redfox73', no pairing |
| kf | Last row weapon icon (grenade, not rifle) | W | M | M | M1 says rifle |
| ribbon | AVENGER medal (killed a teammate's killer) | C | W | C | M2 calls Avenger a weapon |
| ribbon | Skull + 100 + Maverick5389 + KILL chip | C | C | C |  |
| ribbon | +100 XP / 1,247/4,000 | W | W | W | M1 '1,277/4,000'; M2 '7,247/4,220'; M3 '7,247/4,220' (guesses 1,247/4,220) |
| obj | DEFEND A 81 m | C | C | C |  |
| obj | Blue B marker at lower left | C | M | C |  |
| other | Green squad marker 1 | C | W | C | M2 calls it a ping on the wall |
| other | Red-tinted enemy soldier at left | C | M | C |  |
| squad | Squad Laperdy / nckid_111 (highlighted) / jalolo77 / redfox13 | C | W | W | M2 'Laperoy', 'jelalo77'; M3 'jelalo77' |
| ammo | 25 /177, 21/42, gadgets 3 4 X 2, G 2 | C | C | C |  |
| map | Minimap 'Summit Center' | C | C | C |  |

### 300_27.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape N 30 60 E | C | C | C |  |
| banner | DOUBLE POINTS | C | C | C |  |
| obj | EXTRACT DATA DRIVES 00:56 + '1 DATA DRIVE' marker | C | C | C |  |
| obj | Ranking #2 TO ADVANCE: 1 WARLOCK 34 (own) / 2 SILVERBACK 31 / 3 GAMBIT 16 | C | C | C |  |
| kf | redfox13 [pistol, headshot] unread-thorn4 / redfox13 [X] unread-thorn? | C | W | C | M2 '... ; ... GAMBIT ...' |
| kf | Third row pink killer [SMG] ~'ENIGMA_TWO' (blurred) | M | W | M | M2 invents a GAMBIT row; M1/M3 honest '...' |
| obj | DELIVER marker with name tag and yellow revive icon, 26 m / 68 m | C | W | C | M2 '28 m' for the left marker |
| obj | Rows '1 KILL' / '2 Lich?30 KILL' | C | W | C | M2 reads them as tags over a body; meaning of the rows unsettled |
| ribbon | KILL CONFIRMED + 125 | C | W | C | M2 calls 125 damage |
| other | Teal squad marker 68 m at left | C | W | W | M2 '28 m'; M3 '66 m' |
| other | Right nametag 'Lichs30'/'Liche30' | U | U | U | spelling unresolved |
| other | Subtitle 'The Handler: Your squad's combat-effective. Not long to go now. Dig deep and close it out.' | C | C | C |  |
| map | Minimap with red border and 'TRACKED' label | C | W | W | M2 'RAGKED' hacked/racked; M3 'RACKED' as stacked containers |
| squad | Squad ~'Lic?c08' / 'FIG...629' / 'TrolSLD' / redfox13 | C | W | W | M2 and M3 put the right-hand tag 'Liche30' in row 1 |
| ammo | Pistol 22 /12, gadgets 4 1 3, G 2 | C | W | C | M2 '22 /712' |
| other | Right warning icon stack with 6 | C | C | C |  |

### 294_40.0

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| chat | Top chat line cut off ('...: what happened?') | M | M | M |  |
| chat | MommyMoth: rpg'd the attack heli | C | W | C | M2 'affack' |
| chat | redfox13: noice / redfox13: *noice / MommyMoth: no Ice* | C | C | C |  |
| chat | RC9HD: *nice | W | W | C | M1 '*noice'; M2 '"nica' |
| chat | Red name '...FTW: #######' | U | U | U | M1 'NemFTW'; M2 'NoruFT'; M3 'NoruFTW' |
| chat | MommyMoth: there is SO much going on lmao | C | W | C | M2 'Imao' |
| chat | Chat [H] Visibility hint | C | C | C |  |
| kf | Fonzie [rifle] Loo the Big | W | W | C | M1 'Coo the Big'; M2 'Fonéle'/'Looile Bin' |
| kf | Rows with victims Fonzie, Danath, gremlinz_united | C | W | C | M2 'gremlinzRanited', no rows |
| kf | Row with victim ~'vasilev' (blurred) | M | M | M |  |
| obj | Compass 30 60 + score bar 3 | C | C | C |  |
| obj | 00:01 AWAITING BOMB LOCATION | C | C | C |  |
| banner | LAST SQUAD MEMBER ALIVE | C | C | C |  |
| other | DEPLOY PARACHUTE prompt | C | C | C |  |
| ribbon | +99 XP | C | C | C |  |
| obj | Objective F marker | C | C | C |  |
| other | White X marker at right | C | M | M |  |
| squad | Squad Fonzie (alive) / gremlinz_united (X) / MommyMoth (X) / redfox13 | C | W | C | M2 says three teammates are down |
| ammo | Primary weapon name HOFF-1500 | C | C | W | M3 calls it a gadget name |
| ammo | 37 /185, 21/42, gadgets 3 4 X 2 | C | C | C |  |
| map | Minimap with F, C markers | C | C | C |  |

### 310_16.5

| Kind | Element on screen | M1 | M2 | M3 | Note |
|---|---|---|---|---|---|
| map | Heading tape 20 150 S 210 240 | C | C | C |  |
| obj | Top-right counters 10 / 25 / 4 | C | W | C | M2 calls them team tickets |
| kf | Row 1 jaayparedes [rifle, headshot] II JangoFett II | W | W | W | M1/M3 'jeayparedes'; M2 pairs jaayparedes with WolfRunner |
| kf | Row 2 WolfRunner [SMG] XxBroly37xX | C | C | C |  |
| kf | Row 3 GreazyyDonDada [rifle] StormierCoast55 | W | C | W | M1 'GreezzyDonDada'; M3 'GreezyyDonDada' |
| kf | Row 4 jaayparedes [rifle] II JangoFett II | W | W | W | all 'jeayparedes' or 'JangoFett II' |
| kf | Row 5 WolfRunner [X] BigRedx | C | C | C |  |
| banner | SQUAD WIPE banner | C | C | C |  |
| ribbon | DOUBLE KILL + skull row + 805 | C | C | C |  |
| ribbon | Chips KILL x2 / KILL CONFIRMED / SQUAD WIPE | C | M | C |  |
| obj | '2 Kill(s) Required' with ring | C | C | C |  |
| ribbon | +805 XP / 1,010/2,000 | C | C | C |  |
| squad | Squad Highflights (eye) / unnamed X downed / WolfRunner (player, low health) | C | W | C | M2 lists only WolfRunner and turns 'Highflights' into a 'Highlight' prompt |
| ammo | 00 /205, secondary 15/10?, gadgets 4 X 2, G 3 | C | C | C | secondary reserve '100' (M1) vs '108' (M2/M3) unresolved |
| other | Purple hit arc | C | M | C |  |
| other | Two dead enemies on ground | C | M | C |  |
| other | Green weapon-pickup marker at right | C | W | C | M2 calls it an enemy/squad ping |
| other | Floating loot icons + drop arrows | M | M | C |  |
| map | Minimap with arc | C | C | C |  |

