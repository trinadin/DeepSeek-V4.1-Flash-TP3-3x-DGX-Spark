# Troubleshooting

Symptom → first action. The boot directory and `status`/`logs` are the
primary evidence; every entry here points at a command, not a guess.

| Symptom | First action |
|---|---|
| `preflight` says a missing HCA/interface | Re-read `NCCL_IB_HCA` from `ibdev2netdev`; the name is the HCA prefix, not the netdev. Check `NCCL_SOCKET_IFNAME` is the management interface, not a RoCE port. |
| `preflight` says MTU < 9000 | Set the RoCE netdev MTU to 9000 on both ends of each pair; the recipe expects it. |
| `preflight` says no RoCE v2 GID | Check the port is active and the GID table; `show_gids` must list a v2 entry. On stock PYNCCL the engine's `NCCL_IB_GID_AUTO=1` still needs the GID present. |
| `start` exits immediately | `./launch/ds41-flash-tp3-up logs head`; read `BOOT RESULT`. Common: an image gate mismatch (image moved), a missing kit, or a config placeholder. |
| `/health` never turns 200 | `logs head` and `logs w1`; look for the first NCCL/IB error, then for an engine OOM. `start --wait` exits non-zero and prints `container: exited` when it sees the exit. |
| Workers cannot join the head | Check `HEAD_IP`, `DIST_MASTER_PORT`, SSH trust; `status` shows container state per box. NCCL log is `logs/nccl/nccl-rank*.log`. |
| `KIT-MD5` fails at start | Re-run `stage-env`. The manifest covers `tp3-kit/`, `patches/`, `tools/`, `docs/`; a hand edit on a box is detected. |
| `warm` says MISSING root fix | `DS41_ROOTFIX=1` but the kit did not arm; check `/kit-rootfix` mount and `docker logs` for the installer refusal. Re-stage and start fresh. |
| `warm` says MISSING engram self-check | Send one plain and one spec request first; the engram self-check latches on first use. With `DS41_ENGRAM_HOST_HASH_STRICT=1` a mismatch fails the boot instead. |
| A short chat hangs after a client abort | The root fix settles the stale reservation; if it persists, capture `logs head`, `status`, and the request ids for a bug report. |
| Slow SSH / slow shell while serving | Host memory pressure, not networking. Read the memory floor in `docs/ARCHITECTURE.md`; drop the page cache at a quiet point. |
| Vision answer is wrong at large batch | Batch the images smaller; this is the documented drift, not a kernel failure. |
| `docker restart` then gate fails | Use `stop` + `start`; restart keeps the runtime-patched files and is not a fresh boot. |
| `warm` says MISSING tokenization piece cache installed | `DS41_TOKENCACHE=1` but the kit did not install. `docker logs` carries the installer's refusal (a `deepseek_v41.py` that is not the stock file, or a checkpoint whose `config.json` is not this model type) or the test's failure. Re-stage and start fresh; `DS41_TOKENCACHE=0` boots the stock encode. |
| `warm` says MISSING V4.1 literal tokenization installed | `DS41_ESCAPE=1` but the kit did not install. `docker logs` carries the installer's refusal (a tokenizer file that matches neither the pristine nor the piece-cache pin, or a `config.json` of another model type) or the shape/golden failure. Re-stage and start fresh; `DS41_ESCAPE=0` boots the stock tokenizer (with `DS41_TOKENCACHE=0` also off, the pristine one). |
| The API server has grown / head margin gone | Confirm the piece cache is engaged first: the container log should carry `DS41-TOKENCACHE serving: first call over` once a prompt of at least ~20K characters has been served (FIXLOG 48; `DS41_TOKENCACHE=0` runs the stock encode). With it engaged, the remaining growth is the known issue (FIXLOG 39 and `KNOWN-ISSUES.md`): plan a quiet-point restart. Do not confuse it with the model pool; a smaller KV pool does not fix it. |
