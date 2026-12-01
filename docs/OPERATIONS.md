# OPERATIONS — ds41-flash-tp3

The runbook for a lane that is already booted. The README covers the
architecture and the boot; this file covers the day-two questions.

## Where the boot stands

The wrapper writes one log per box and one probe file per box:

| Box | Boot log | Probe / verdict (on that box) |
|---|---|---|
| head (rank 0) | `/tmp/ds41-boot-head.log` | `/tmp/ds41-boot-probe.txt` |
| worker A (rank 1) | `/tmp/ds41-boot-w1.log` | `/tmp/ds41-boot-probe.txt` |
| worker B (rank 2) | `/tmp/ds41-boot-w2.log` | `/tmp/ds41-boot-probe.txt` |

The probe writes `RAM-PROBE FINAL`, `HEADROOM GATE` and `BOOT RESULT` at the
end of a boot. The boot logs are overwritten by the next `start`; copy them
if you need them. `docker logs ds41-flash-tp3` shows the current container's
stdout and `docker exec ds41-flash-tp3 env` shows the resolved environment.

## Start, stop, restart

```sh
./launch/ds41-flash-tp3-up health          # :8600 on the head
./launch/ds41-flash-tp3-up stop            # docker rm -f on all three boxes
./launch/ds41-flash-tp3-up start --yes     # removes any old container first
```

**`start` is destructive by design:** it drops the page cache, removes any
existing `ds41-flash-tp3` container on each box, then creates a fresh one.
The bootstrap applies its post-gate kits inside that container's writable
layer; `docker restart` is **not** a fresh boot and can fail the engine-
identity gate because the patched files no longer match the stock pins. Stop
and start through the wrapper instead. Wait for `/health` (typically about
five to six minutes); then run `docs/VALIDATION.md`.

## Security

- The engine listens on **`:8600` with no API key or TLS**, under
  `--network host`. Treat it as a management-LAN service. If it must be
  reachable beyond that LAN, put an authenticating reverse proxy in front
  and expose only the proxy.
- `/health`, `/v1/models`, `/metrics` and the inference endpoints share that
  listener. The recipe's validation assumes direct access; the proxy is an
  operator addition, not part of the boot.
- The container runs with `--security-opt seccomp=unconfined` (io_uring),
  `--ipc host` and `IPC_LOCK`; this is required by the b12x loader and the
  disk-table reader.
- No secret is stored in this repository. Site-specific values live in
  `config/cluster.env`.

## Switches and rollback

Every runtime overlay is one variable. A container recreation picks up the
new value; there is no in-place hot switch.

| Switch | Shipped | Rollback / effect |
|---|---|---|
| `DS41_W3` | `1` | `0` = stock MoE kernel files; the coded expert-scales kit is off. Costs the documented ~2.5 GiB/rank of weights-side memory. |
| `DS41_MTPBUF2` | `1` | `0` = stock MTP hidden-buffer allocation and runner. |
| `DS41_PIN` | `1` | `0` = stock block recycling; the session-prefix pin is off. |
| `DS41_ENGRAM_HOST_HASH` | `1` | `0` = stock GPU hash + D2H + event-sync path. |
| `DS41_ENGRAM_HOST_HASH_STRICT` | `1` | `0` = self-check mismatch falls back to native; `1` fails the boot loudly. |
| `VLLM_MXFP8_LINEAR_BACKEND` | `auto` | `cutlass` = stock LM-head kernel. |
| `LOAD_FORMAT` | `b12x` | `safetensors` = conservative loader (slower, more page cache). |
| `B12X_AUTOTUNE` | `0` | `1` = per-shape tuning (slower boots, arena risk under memory pressure). |
| `PAR_PREFILLS` | `1` | above 1 needs the policy flag and changes the decode mixing. |
| `VLLM_ENABLE_ROCE_ALLREDUCE` + `SPARKNET_ROCE_TOPOLOGY` | unset | set both to arm the optional one-shot transport; one without the other is refused. The fenced NCCL `.so` is optional at boot and warns when absent. |

`DS41_PIN`, `DS41_W3`, `DS41_ENGRAM_HOST_HASH` and `DS41_MTPBUF2` are
read by the bootstrap; the remaining switches are read by the engine.

The KV reservation (`KV_CACHE_MEMORY_BYTES`) and the step budget
(`MAX_NUM_BATCHED_TOKENS` / `PREFILL_TOKENS_PER_STEP`) are a pair: change
them together, then recreate the container and take a new memory-floor
reading.

## Monitoring and triage

- `/metrics` carries the scheduler counters: `num_requests_running`,
  `num_requests_waiting`, spec-decode acceptance, and the KV usage gauges.
  A rising waiting count with a flat running count is admission pressure,
  not a crash.
- `/health` returning 200 is only liveness; it does not prove generation.
  VALIDATION 2/3/9 are the generation checks.
- `docker logs ds41-flash-tp3` carries the engine log. The bootstrap prints
  one line per kit it armed; `[ds41-w3] self-check PASS` is the coded-scale
  plane's log line, and the engram kit prints its plain/spec self-check lines
  on first use.
- NCCL's own log is `/tmp/nccl-rank{0,1,2}.log` **inside** the container and
  is lost when the container is replaced. Copy it before a stop.
- Slow SSH or a slow shell on a serving box is host memory pressure, not a
  networking mystery. Read the host floor before opening more connections.
- If the engine is gone, read the boot log's last `BOOT RESULT` and the
  container's tail; the failure classes are in `docs/FIXLOG.md`.

## Capacity and limits

- The pool is sized for a large KV reservation at 1M context, not for the
  largest possible token count. `MAX_NUM_SEQS` caps live sequences; the
  pool depth is not a promise of that many simultaneous streams at full
  context.
- The shipped 4096 step budget is a **ceiling** on this scheduler. A step of
  8192 makes a waiting chat wait the whole prefill; a step of 16384
  OOM-killed workers during compilation.
- Deep prefills are expensive by design: the threshold clip buys ~1 s
  arrivals at the cost of a ~31–41 % longer cold fill. A resumed 1M-context
  session pays its own prompt prefill before it decodes.
- Vision adds host image-cache memory; the shipped cap is 0.5 GiB per
  process. A very large image is processed without caching, never refused.
- The full checkpoint is ~510 GB per box; the b12x compile cache and the
  persistent caches add disk. Stage with room for both plus logs.

## First 30 minutes

1. `preflight` → one green line per box.
2. `stage-env` → one copy per box; the patch kits must be present.
3. `start --yes` → wait for health; read the three boot logs' `BOOT RESULT`.
4. Run `docs/VALIDATION.md` gates 1–11, including the kit log lines.
5. Read the memory floor and set the reserve/valve if this node carries the
   API server.
6. Record the values you changed; a fresh container is the only way back to
   stock.
