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
| The API server has grown / head margin gone | Plan a quiet-point restart; the growth is a known issue (FIXLOG 39). Do not confuse it with the model pool; a smaller KV pool does not fix it. |
