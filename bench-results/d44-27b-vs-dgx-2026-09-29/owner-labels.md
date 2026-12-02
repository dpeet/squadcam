# Owner ground truth for the D44 hard clips (Devon, 2026-09-29)

These four clips are where the DGX Flash-Next and the RG 27B verdicts disagreed in D44. The owner labeled them after a frame review, and these labels are the ground truth for tuning detection. Each clip lists what happens, then how each model fared. "27B" is the `router.jsonl` leg (rg:qwen27b-a100); "DGX" is the `dgx.jsonl` leg (qwen38-flash-next-nvfp4-mtp).

## 297: Battlefield 6, Tank Buster from behind barriers. Post: yes

- **What happens:** the player places a mobile respawn, loots at a supply truck (a Long-Range Launcher pickup prompt appears at ~4 s), then at ~40 s scopes an **M1A2 SEPv3 (an Abrams-style tank)** across a parking lot with the **RPG-7V2** (per the HUD label, plus the RPG warhead reload afterwards). He kills it for the Tank Buster badge (+400).
- **Game fact:** the Tank Buster badge is awarded for an IFV as well, and the game counts the IFV as a tank.
- **27B:** right about both the weapon (RPG-7V2) and the target (tank).
- **DGX:** wrong about the weapon ("Long-Range Launcher", misled by the pickup prompt) and the target ("IFV").
- **Claude's frame review got the target wrong:** it called the vehicle an IFV; the owner corrected it to a tank.

## 294: Battlefield 6 Obliteration, last squad member alive. Post: no (0.6 no-post is right)

- **What happens:**
  1. A rifle fight.
  2. An RPG hit on a vehicle (+25 vehicle damage).
  3. The player is downed by a Traverser vehicle, then a death screen and deploy map.
  4. At ~38 s he **respawns into a UH-79 helicopter that is shot down immediately**.
  5. He parachutes as "Last Squad Member Alive" onto a roof where "Bomb Located" appears.
- **DGX:** right on the RPG hit, and its "respawns into a jet that is immediately destroyed" is nearly right (an aircraft, destroyed at once; the aircraft type is wrong). Right to not post.
- **27B:** skipped the RPG hit and the aircraft, and was overconfident to post (0.9).
- **Claude's frame review got this wrong:** it called the aircraft event invented. The owner corrected it.

## 290: Battlefield 6 Escalation, Siege of Cairo. Post: yes, clearly

- **What happens:** the player is downed, respawns into a Bradley IFV, then an infantry push in the alleys with **4 kills in a handful of seconds** (it looks like 5, but the kill feed proves 4; owner, 2026-09-29) and the objective neutralized. The fast multi-kill is the highlight.
- **27B:** right to post (0.85). It skipped the Bradley.
- **DGX:** got the Bradley right, but undercounted the kills ("three") and was wrong not to post (0.6).
- **Owner:** POSTED it.

## 296: Battlefield 6, helicopter jump into an RPG triple kill. Post: yes

- **What happens:** the player is the door gunner. He jumps at ~38 s, parachutes, lands at ~41.6 s, "hits the ground running", pulls out the RPG and gets a double kill at 44.1 s, then a triple kill with a vehicle destroyed at 45.1 s. It's a classic cinematic Battlefield moment.
- **DGX:** got the order right: parachute, land, then fire.
- **27B:** wrong, with "triple kill with an RPG mid-air".
- **Both** posted at 0.95, which is right.

## What this says about tuning

- **Post judgment:** the highlight is often a burst, like 4 kills in seconds, or a cinematic sequence (a jump, landing, and RPG triple kill). The models under-weight a fast multi-kill (the DGX on 290) and over-weight banners without action (the 27B on 294).
- **Event detail:** both models skip events and confuse similar things, like pickup prompts versus the weapon in hand, and IFV versus tank.
