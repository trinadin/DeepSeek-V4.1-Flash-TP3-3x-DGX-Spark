---
license: mit
base_model: MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored
library_name: vllm
tags:
- serving-recipe
- vllm
- dgx-spark
- tensor-parallel
- long-context
---

# DeepSeek-V4.1-Flash on 3× DGX Spark — TP=3, 1M context, stock hardware

**v2.21.1.** Serve the full MoonMath 1214 checkpoint on three NVIDIA DGX
Spark GB10 nodes as one OpenAI-compatible endpoint: **1,048,576 tokens of
context, 64 concurrent sequences**, no swap, THP, MOK or kernel surgery.
This recipe supplies the site configuration, a small in-container memory
layer, the page-cache valve and the validation record for the pinned
`spark-ds41f` source revision (the 1221 release plus 44 thin engine patches
and TileLang kernels).

Every number below was measured on this hardware; rounded values are
labeled and detailed gates live in [`docs/VALIDATION.md`](docs/VALIDATION.md).

## At a glance

| | |
|---|---|
| Model | MoonMath 1214 uncensored, native checkpoint (no re-quantization) |
| Hardware | 3× DGX Spark GB10 on a 200G RoCE triangle; stock 4 KiB kernel |
| API | OpenAI-compatible on `:8600`; model ids `uncensored`, `main`, `deepseek-v4.1-flash` |
| Context / concurrency | 1,048,576 tokens / 64 sequences |
| KV pool | 5,485,052 tokens at 1M (5.23× a full-length request) |
| Decode throughput | 65 tok/s single stream; 727–830 tok/s at 32 streams; 932–984 tok/s at 64 (two-boot range) |
| Prefill / 1M decode | about 8.3K tok/s at 64K and 7.9K at 940K; 1M decode about 80–84 tok/s after about 159 s |
| Memory posture | admission floor 1400 MiB; steady guard 1 GiB; retention cap 32 MiB; aged-head relief 185 MiB |
| Image / source | locally built `spark-ds41f:exp-v116-r1` at `c39c477786ca4b5622149470710f5c1126ecaf29` |

## Current release — v2.21.1

v2.21.1 is a documentation audit release: no runtime, config, layer, image or
measured result changed from v2.21.0. The front page now states what the
recipe is, the headline numbers, how to run it, and what is still open; the
full release history lives in [`CHANGELOG.md`](CHANGELOG.md).

- **Aged-head relief can run alongside active work.** Relief depth is
  185 MiB (floor 1215 MiB) and counts every active reservation, the retention
  ledger and the head's reserve. The depth is clamped to
  `min(185, 100 + active + head_reserve)` so the required level never falls
  below the previous relief-100 minimum (`1400−100+Q`; 1332 MiB at Q=32).
  At the observed low band, one 410K-token request can run beside a 1024 MiB
  head instead of forcing the lane idle.
- **Why:** under sustained mixed-size load the previous release recorded 14
  request-level admission timeouts. All logged timeouts were 959–1024 MiB
  reserve heads while smaller backfills kept the lane active; relief100
  required an idle lane and rarely fired. No guard kill or restart occurred.
- **Validation:** **48/48** layer tests; functional card **55/56** (all
  non-speed gates passed), soak, low-baseline, relief liveness, recovery and
  post-recovery nine-chat gates passed. High-concurrency speed cells varied
  between boots; the evidence and
  the two open caveats — the Q=0 relief buffer and active-relief live count —
  are summarized under [Validation](#validation).

## Performance

Three DGX Sparks, thinking off, 200 generated tokens per stream, temperature 0.
High-concurrency cells are shown as the **rounded range across two identical
v2.21.0 boots**; c64 uses nine repetitions per boot, other cells three.

| concurrent streams | aggregate tok/s | per stream |
|---:|---:|---:|
| 1 | 65 | 65 |
| 4 | 225 | 56 |
| 8 | 410 | 51 |
| 12 | 529 | 44 |
| 16 | 587–648 | 37–40 |
| 32 | 727–830 | 23–26 |
| 64 | 932–984 | 15 |

The c16 spread includes one outlier repetition (645/465/649 tok/s, median
645); the c32 boot means were 830 and 727 tok/s (medians 845 and 756), and
the c64 means were 984 and 932 tok/s (medians 1001 and 930). No admission
path was active during these short-prompt speed tests. Longer prompts do not
show the same spread: cold prefill was about 8.3K tok/s at 64K and 7.9K at
940K, and a 1M-context decode measured about 80–84 tok/s after a first token
at about 159 s.

## Requirements

- Three NVIDIA DGX Spark GB10 nodes cabled as a 200G RoCE triangle.
- A stock 4 KiB kernel (`7.0.0-1027-nvidia`, page size 4096), Docker with the
  NVIDIA runtime, passwordless SSH and `sudo` from the head, and about 480 GiB
  free disk per node.
- The full MoonMath 1214 checkpoint at
  `{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on every node.
- The reference project at commit `c39c477786ca4b5622149470710f5c1126ecaf29`.
- The head must be able to run `/usr/local/sbin/vm-drop-caches` without a
  password prompt for the page-cache valve.

## Quick start

Run from the reference checkout. Replace `ssh_user` and the three node
names/addresses in `config/nodes.json` with the site's values; `config/site.json`
is the shared shape/host overlay.

```sh
git clone https://github.com/trinadin/spark-ds41f.git
cd spark-ds41f
git checkout c39c477786ca4b5622149470710f5c1126ecaf29

cp /path/to/ds41-flash-tp3-3x-spark/config/nodes.json config/nodes.json
cp /path/to/ds41-flash-tp3-3x-spark/config/site.json config/site.json
cp /path/to/ds41-flash-tp3-3x-spark/config/serving-reference-1m-4k.local.json config/
mkdir -p cache
cp -R /path/to/ds41-flash-tp3-3x-spark/layer cache/layer

# Host page-cache valve on the head (user unit; no kernel change).
sudo install -o root -g root -m 0755 /path/to/ds41-flash-tp3-3x-spark/tools/vm-drop-caches \
  /usr/local/sbin/vm-drop-caches
mkdir -p ~/.local/lib/ds41 ~/.config/systemd/user
install -m 0755 /path/to/ds41-flash-tp3-3x-spark/tools/mem-floor-valve.sh \
  ~/.local/lib/ds41/mem-floor-valve.sh
install -m 0644 /path/to/ds41-flash-tp3-3x-spark/tools/mem-floor-valve.service \
  ~/.config/systemd/user/mem-floor-valve.service
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now mem-floor-valve.service

# Build once on the head, then distribute image and checkout.
bin/spark build prepare
bin/spark --cluster-config config/serving-reference-1m-4k.local.json build image --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster sync --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace
```

The layer is mounted from `cache/layer` into the container; there is no
package-install step. The config intentionally reports a qualified-config-drift
warning at start — expected for this custom shape. A warm start reaches
API-ready in about 2.5 minutes; a cold start compiles kernels into the JIT
cache and can take much longer.

Verify:

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
docker logs --tail 200 ds41-flash-tp3 | grep '\[ds41layer\]'
```

`/v1/models` lists `uncensored`, `main` and `deepseek-v4.1-flash`; the KV
metrics should read 5,485,052 tokens and 5.23×. The head layer logs
`admission armed` and `trim armed`. Stop and restart through the reference
CLI (the profile name is required on every `--apply`):

```sh
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster stop --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace
```

## What is in the profile

| item | value |
|---|---|
| reference | `spark-ds41f:exp-v116-r1`, commit `c39c477786ca4b5622149470710f5c1126ecaf29` |
| upstream | canonical vLLM 0.35 (`f07ca06331e1`) + 44 seam patches; TileLang kernels |
| model | MoonMath 1214 uncensored, native checkpoint |
| context / sequences | 1,048,576 / 64 |
| KV | 5,268,045,824 bytes; 5,485,052 tokens at 1M (5.23×) |
| batch / prefill threshold | `--max-num-batched-tokens 4096`; long-prefill threshold 3072 |
| decode | DSpark k=5 adaptive; one renderer tokenizer worker |
| tokenizer / aliases | `--renderer-num-workers 1`; `uncensored`, `main`, `deepseek-v4.1-flash` |
| CUDA graph | capture sizes through 96 rows (`[1,2,3,4,6,8,12,16,24,32,48,64,96]`) |
| memguard | 2 GiB startup / 1 GiB steady, 2 GiB warning line; sampling 30 s |
| in-container layer | admission floor 1400 MiB; reservation 80 MiB/MiB cap 1024; retention 10% cap 32 MiB; backfill; aged relief 185 MiB/300 s (usable while active reservations fit, clamped); optional gate off; trim every 60 s at ≤64 running |
| page-cache valve | head user unit, 1400 MiB true-headroom floor |
| container / port | `ds41-flash-tp3` / 8600 |

The complete field-by-field configuration is
[`config/serving-reference-1m-4k.local.json`](config/serving-reference-1m-4k.local.json);
defaults and field notes are in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

### Memory admission

The ASGI layer in `layer/ds41layer.py` runs in PID 1 of each container. A
generation request waits until `MemAvailable ≥ 1400 MiB + all active
reservations + the retention ledger + its own reservation` (reservation is
80 MiB per MiB of request body, capped at 1024 MiB). When a request finishes,
10% of its reservation enters a FIFO retention ledger capped at 32 MiB and is
released on trim-credited or sustained idle recovery, or rolled at the cap.
Backfill admits the oldest waiter whose reserve fits, even behind a
non-fitting head. A head aged 300 s gets one priority relief at up to
185 MiB below the normal floor; relief counts active reservations and is
clamped so small idle heads keep the old relief-100 minimum. An optional
aged-head drain gate is implemented but off. A wait past 1800 s returns JSON
503 `admission_timeout` with `Retry-After: 5`; `/health`, `/metrics` and the
model list are never held. The layer is fail-open.

`GET /v1/admission` reports the live floor, active reserve, waiters, wait and
timeout counters, retention ledger and scheduler counters
(`backfill_admits`, `relief_admits`, `relief_active_admits`, `gate_blocks`,
`head_wait_s`, `head_reserve_mib`). The page-cache valve only drops clean
cache and never touches engine memory. Full behaviour and switches are in
[`layer/README.md`](layer/README.md) and
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## Validation

All gates below ran on this stack; detailed tables and methods are in
[`docs/VALIDATION.md`](docs/VALIDATION.md) and
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

| gate | result |
|---|---|
| Unit suite | **48/48** layer tests |
| Functional card | **55/56** (c16 mean missed from one outlier; all non-speed gates pass); V1 14/14, V2/V3, 4×200K 4/4, 5×1M 5/5, 16×335K 16/16; 1M decode 83.8 tok/s after 159.4 s |
| Speed | high-concurrency cells vary across boots; every cell passed its 0.97 mean floor on at least one of two identical boots (details below) |
| Six-wave soak | **24/24**, trough 2051.3 MiB, zero waits/timeouts; retention Q≤32 MiB conserved |
| Low-baseline capacity | **9/9** at 2493.0 MiB, zero timeouts, longest hold 245 s, sampler minimum 1558.9 MiB; 13 MiB body returned 200 |
| Relief liveness | 1024 MiB-reserve head waited 301.4 s at A2349.2 MiB and was admitted by relief; sampler minimum 2339.5 MiB (Q=32) |
| Recovery + nine chats | recovery boot passed; post-recovery 9×410K **9/9**, wait_count unchanged, timeout 0, longest hold 0 ms |

**Speed variance, stated plainly.** In the first v2.21.0 boot c16's mean
missed at 0.902× because one repetition read 465 tok/s among 645 and 649
(median 645; 0.992×); c32 and c64 passed at 1.049× and 1.029×. A fresh-boot
speed recheck put c16 at 0.995× and c64 at 0.974×, with c32 at 0.919×
(760/666/756 tok/s — all three below the 0.97 floor, median 0.958×). Across
the two identical boots every cell passed at least once and no admission path
was active during these short-prompt tests, so the variance was accepted as
run noise rather than another full card.

**Open items.** `relief_active_admits` has not yet fired live (the liveness
admission was idle relief); active-work relief is unit- and
simulation-tested. With Q=32 the full-relief floor+Q buffer is 1247 MiB
(223 above the 1 GiB kill line); with Q=0 it is 1215 MiB (191 above), and the
historical ~201.5 MiB drawdown would cross the kill line by about 10 MiB —
**Q=0 remains an open safety risk**. The 24-hour dwell on this runtime, an A/B drift comparison
against the previous release and the optional gate's live behaviour are not
established. An earlier 24-hour v2.20.x live run completed with 230/230
healthy guard probes, zero timeouts and zero kills, one warning episode at
about 1.58 GiB that recovered.

## Known limits

- **Not the reference's qualified shape.** The reference runs its 1M triangle
  on a 64 KiB + memory-saver path; this recipe stays on stock 4 KiB pages and
  does not use host surgery.
- **One renderer tokenizer worker.** Raising it raises the tokenizer memory
  peak on the five-request wave.
- **Text-only validation.** The config carries multimodal fields, but this
  recipe does not re-test vision.
- **Community checkpoint.** MoonMath 1214 is an abliterated build; quality
  parity applies to the tested battery, not universally. See
  [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md).
- **Local image only.** `spark-ds41f:exp-v116-r1` is built locally; there is no
  registry digest. Image IDs can differ by Docker store even with identical
  content; the content checks compare layers, config and source tree.
- **Admission is a safety mechanism, not a guarantee.** Under sustained
  pressure a request can reach the 1800 s admission limit and receive a 503;
  the service itself stays up. Relief's Q=0 margin is the open risk noted
  above.
- **Single-setup, rounded numbers.** Not a multi-seed guarantee; high-
  concurrency speed varies between boots.
- **No automatic restore daemon.** After a node reboot or guard stop, run
  `cluster start` again. The page-cache valve survives engine restarts, but
  it only drops clean cache and cannot reclaim process memory.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — engine, shape, memory layer, lifecycle.
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — every field and default.
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — gates and results.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — price, context, concurrency and headroom.
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — build, start, stop, verify, rollback.
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — guard kills, layer logs, valve.
- [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) — comprehensive limits and caveats.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — why this stack, and what was rejected.
- [`docs/IMAGE.md`](docs/IMAGE.md) — image provenance and content identity.
- [`docs/API.md`](docs/API.md) — endpoints, sampling, thinking and tools.
- [`docs/FIXLOG.md`](docs/FIXLOG.md) — findings and traps.
- [`layer/README.md`](layer/README.md) — memory layer, switches and tests.
- [`CHANGELOG.md`](CHANGELOG.md) — full version history and release evidence.

## License

MIT. The reference and vLLM portions are Apache-2.0; the MoonMath 1214
checkpoint carries its own model license. See [`LICENSE`](LICENSE) and
[`docs/IMAGE.md`](docs/IMAGE.md).
