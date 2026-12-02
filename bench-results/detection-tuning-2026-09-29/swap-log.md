# Swap log (detection tuning, 2026-09-29)

Times are UTC. One row per model change on a GPU.

| time | GPU | from model | to model | restored at | note |
|---|---|---|---|---|---|
| 22:10:46Z | violet2 (RG A100, hold 165666) | flash-next-a100 (llama.cpp, rg-api-launched, port 18001) | qwen27b-a100 (terminal `rg.sh up --jobid`, :8445) | not restored (the owner chose the rg.sh swap; the hold stays the owner's) | owner accepted the auto-text 404 risk while the rg-api registry still names flash-next-a100 |
| 23:40Z | DGX GB10 (the model server) | qwen38-flash-next-nvfp4-mtp (production auto-vision) | swift1.5-flash-next (kf-swift-fn, sglang nightly, :30022, NEXTN on) | 00:55:31Z (ready; router auto-vision 200, lane dgx) | owner-approved production window; Swift READY 23:52Z after 707 s, MTP draft loaded; production down 75 min; unloaded via the model server `/api/models/unload` |
| 00:38Z | violet2 (hold 165666) | qwen27b-a100 (base 27B, V2-07w) | swift27b-a100 (Swift1.5 27B AWQ, V2-07s, no draft) | not restored (hold is the owner's) | D5; terminal rg.sh on :8445 |
| 02:14Z | violet2 (new hold 165679, owner-queued, ends 06:12Z) | flash-next-a100 (rg-api auto-launch, port 18003) | qwen27b-a100 (base 27B, V2-07w, terminal rg.sh :8445) | not restored (hold is the owner's) | fps sweep on the seqdelta winner; same auto-text 404 risk the owner accepted for 165666 |
| 06:08Z | DGX GB10 (the model server) | qwen38-flash-next-nvfp4-mtp | qwen3.8-27b-vl (DGX NVFP4 27B, sglang) | 08:29:47Z (flash-next ready, router 200) | owner: box idle ~7 h; seqdelta on the DGX's own 27B build |
| 06:11Z | violet2 (new hold 165706, 2 h, placed via rg-api grab, follows 165679) | none (165679 ended 06:12Z) | qwen27b-a100 (rg-api launch, registered: router routes auto-vision to it) | released 06:16:23Z at the owner's request (single-shot lane dropped; never benched) | owner: grab a couple more hours of violet2 |
| 09:40Z | DGX GB10 (the model server) | qwen38-flash-next-nvfp4-mtp | swift1.5-flash-next (kf-swift-fn, :30022) | 10:56:16Z (flash-next ready, router 200) | owner: compare the Swift variants; seqdelta 1 fps, 4 hard clips x 3 |
