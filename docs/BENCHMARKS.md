# Benchmarks and comparisons — ds41-flash-tp3

All figures are single-boot point estimates on this hardware class and are
reported with the conditions around them. The last full card was measured on
the **1017 checkpoint** under the **pre-v1.25.0** profile (DSpark k=5,
`MAX_NUM_SEQS=8`, threshold 2048); the cards state the transport posture of
their decode rows. The 1214 checkpoint entered at v1.24.0, v1.25.0 changed the
default depth, sequence cap and threshold and installed the mHC tile and
admission gate, and v1.26.0 changed the shipped checkpoint to its MoonMath
build. None presents a new full card, so the historical rows below are not
claims for the current defaults.

## The v1.26.0 checkpoint update

v1.26.0 ships the 1214 MoonMath abliterated checkpoint. The upstream 1214 base
and this build share the architecture, quantisation, tokenizer and metadata;
no tuned serving constant changed. The build passed the capability,
quality-degeneration (against two baseline runs), refusal/empty,
million-token-needle and NaN gates; a paired knowledge axis was reported at
parity (the bootstrap interval included zero), and the KV pool was unchanged.
Those gates and readouts are correctness checks, not a new speed card. The
last full card remains the 1017 one.

## The v1.25.0 profile update

The shipped profile now uses DSpark k=3 with `MAX_NUM_SEQS=12`, the nominal
1024 long-prefill threshold, the bootstrap-installed mHC tile and the
front-door admission gate. The root-fix kit's R8 clause still governs the
default-priority running-pass clip (see [Decisions](DECISIONS.md)). This
release is a configuration and wiring alignment, not a new performance card.
The last full card was taken on the 1017 checkpoint under the previous
profile. The relative depth-dial and threshold trade-offs from the earlier
measurements are in [Architecture](ARCHITECTURE.md); see
[Configuration](CONFIGURATION.md#the-v1250-profile-update) for the exact
config changes.

## The v1.24.0 checkpoint update

v1.24.0 moves the base checkpoint to DeepSeek-V4.1-Flash-1214 and enables the
literal-tokenization fix; every tuned serving constant is carried unchanged, and
the only config values that change are the checkpoint path and the new
`DS41_ESCAPE` switch (see
[CONFIGURATION](CONFIGURATION.md#the-v1240-checkpoint-update)). The carded
rows on this page were measured on the 1017 checkpoint and are not re-measured
here; v1.24.0 makes no new speed claim.

## Public-stack card (2026-12)

This card, and the sections below it, record measurements made before
v1.25.0. They are retained for provenance, not as descriptions of the
current defaults.

One fresh boot of the **published v1.17.0 configuration** (clean checkpoint,
DSpark k=5, `MAX_NUM_SEQS=8`, threshold 2048, root fix ON, MTP-buffer skip,
engram host-hash, PYNCCL) on the three boxes. Instruments ran on the head
(direct loopback SSE, greedy); the lane was quiet.

| Metric | This boot |
|---|---|
| Prose decode, c1 | **43.56 tok/s** (10 reps, 40.82–47.20) |
| Prose decode, c4 | **93.04 tok/s** (10 reps, 87.12–99.15) |
| Prose decode, c8 | **136.50 tok/s** (5 reps, 132.77–140.30) |
| Prose decode, c12 | **115.49 tok/s** (5 reps, 113.04–118.08); the then-shipped `MAX_NUM_SEQS=8` queued four streams, so c12 is below c8 by construction |
| Deep fill, 350K nominal (~285K real tokens) | **80.3–80.8 s**, TTFT measured |
| Arrival p50 beside that fill, **v1.22.0 posture** | **a few seconds** (measured 3.4–4.1 s beside two deep fills with `PAR_PREFILLS=2`; the pre-v1.22.0 rows above were carded at one prefill slot) |
| Arrival p50 beside that fill | **1.48 s** (six small chats; 1.45–1.69 s) |
| Abort repro | **3/3 PASS**, short-chat TTFT **1.17–1.22 s** |
| Quality battery | **14/14 PASS** (constrained capability + distribution profile) |
| Root fix | install + `verify --expect patched` PASS (3/3 patched); abort-path and c12-queue settlements logged |

The prose rows are the `prose-card` ruler (200 tokens, greedy, direct SSE);
they are **not** the counting-class rows in the table below, and the c12 row
is a queued class, not a second 8-stream reading. The fill figure is the
probe's 350K **nominal** prompt (~285K real tokens by the probe's own
calibration); the ~89 s value in the table below is the real-350K component
receipt — do not compare the nominal and real figures directly.

## The v1.22.0 posture, and what it moves

v1.22.0 ships **two prefill slots** (`PAR_PREFILLS=2`) and the deep-fill chunk
back at **4096** (the full step budget). The reason is mechanical: at one slot a
chat arriving beside a deep fill could only enter by leaving room in the *same
step*, which is why the earlier posture halved the chunk — a deep fill then paid
about a tenth of its wall to keep arrivals fast. Two slots admit the arrival
alongside instead, so the chunk goes back to full and the fill gets that tenth
back.

- Deep fill, real ~350K: **~76 s** — the figure this page has always named for
  the unclipped point (against ~89 s at the half chunk, ~110 s at the 1024
  threshold).
- Arrival beside a running deep fill: **a few seconds** (3.4–4.1 s measured
  beside two deep fills), against ~1.5 s at the half chunk with one slot, and
  the whole fill at no clip.
- A larger step budget (`MAX_NUM_BATCHED_TOKENS` 8192 with the pair moved
  together) was measured and **rejected**: with the clip at 4096 one request
  cannot use more per step, so it bought no fill time, doubled the arrival wait
  and cost ~5 % of the KV pool.

The rows above are the v1.17.1 card at the earlier posture; the two lines this
section names are the measured deltas from the same probe on the same image, and
a full card at the v1.22.0 posture is the next round.

## The v1.23.0 posture, and what it moves

v1.23.0 changes three tuned values, each one variable away from v1.22.0 and each measured on the
same image and probes. v1.22.0 changed *two* dials in one direction — a bigger deep-fill step and
a bigger sharing slice for prefill — and this release moves both back one notch after measuring
what they cost a *streaming* chat, then adds the one thing that makes a cold start fast.

- **The step pair goes to 2048** (`PREFILL_TOKENS_PER_STEP` and `MAX_NUM_BATCHED_TOKENS`
  together — the engine refuses a cap above the budget). A step is what a decoding chat waits
  behind, so this roughly halves the worst inter-token gap a running chat sees while another
  chat prefills (about **0.9 s** against **1.5 s**) and gives back about 120,000
  tokens of KV workspace, at about a tenth of the deep-fill speed (**~85 s** against **~76 s**
  on a 350K fill). Warm-turn first-token time also improves (**~2.8 s** against **~3.7 s**) because
  a newcomer's own fill gets a slot sooner.
- **The decode-under-prefill share goes to 0.1.** The share decides how *many* lost steps a
  streaming chat meets; the step decides how long each one is. At 0.1 the number of those gaps
  halves again and the decode rate rises about a seventh, while a solo deep fill is unchanged
  (a fill that competes with nothing is not share-limited). The stall *length* does not move —
  that is the step's business.
- **The large-prefill boost ships on**, with a configurable lifetime (`1800 s`). While a fill of
  at least 32K tokens is in flight the scheduler gives prefill three steps in four instead of the
  share's one in ten. That is what a cold start costs: a **400K-token chat opening beside a live
  decode reaches its first token in about two minutes**, against roughly twelve with the share
  alone. The price is explicit and measured: the chat that is streaming while the fill runs drops
  to about **2 s per token** until the fill lands.

All three were adopted on three-boot sweeps with quality 14/14, no OOM, and a soak of repeated
three-way 150K waves at a ~2.3 GiB headroom trough; the 1M context still answers a needle probe
at a ~1.04M-token prompt inside a 4.8 GiB pool.

## Served numbers

This table is the last full card, measured on the 1017 checkpoint before
v1.25.0. The v1.25.0 default changes the depth, sequence cap, threshold and
installed kits; these numbers are not re-cast for it.

One **reference** profile (gmu 0.85, 1M context, kernel autotune off, engram
on NVMe, host-hash kit installed). **Transport posture:** the
decode-throughput rows (single-stream and 4/8/16 aggregate) are carded with
the optional one-shot transport armed; the deep-prefill and arrival rows are
not. A stock quick-start boot
runs PYNCCL and lands roughly the documented deltas lower — ~5% single-stream
and ~12–15% on the two-stream aggregate (see [Transport](ARCHITECTURE.md#transport-nccl-today-one-shot-optional)).

**The profile of the last full card** (~4.8 GiB KV with the KV-accounting overlay —
the "capacity overlay" below — DSpark k=5, **two parallel prefill slots**, the
**large-prefill boost on**, the 2048 long-prefill threshold and step pair,
**root fix on**, `MAX_NUM_SEQS=8`):

| Metric | Value |
|---|---|
| Single-stream decode (counting-task) | **~105 tok/s** (prose-class ~35–44) — carded on the reference profile |
| Aggregate decode (counting-task, idle lane) | 1× **~105** · 4× **~270** · 8× **~420** · 16× **~470 tok/s** (prose-class spanning ~65–95 across the ladder; zero preemptions) |
| Deep-prefill wall (cold ~350K, this hardware class) | **~85 s at the shipped 2048 step pair** (the step's price against ~76 s at 4096); the 1024 step was measured and not adopted (~112 s for another 0.3 s off the stall), the 1024 arrival threshold is ~110 s, the unclipped point ~76 s |
| Host memory under concurrent cold prefills | the transient scales with the **step budget**, not the chunk — see [The prefill step budget](ARCHITECTURE.md#the-prefill-step-budget-is-the-memory-lever); the paired **2048** layer (with the coded expert-scales kit, the shipped default) is half the 4096 transient that held worst-moment available memory in a ~0.6–0.8 GiB band across a four-fill shape, and eight concurrent deep fills complete end to end; with `DS41_W3=0` the margin is materially thinner — card your own |
| DSpark MTP hidden buffer | **80 MiB/rank less allocation** (2048 × 4 × 5120 × 2 B), source-exact; no speed claim — see [Speculative decode](ARCHITECTURE.md#speculative-decode-the-shipped-default-and-the-depth-dial) and `../patches/ds41mtpbuf2/` |
| Front-end memory over long sessions | with the tokenizer piece cache on (shipped): roughly an eighth of a GiB of growth over three sessions to ~420K tokens, against roughly half a GiB with the stock encode — token ids identical; measured on an alternate-weights build under the concurrent-serving tier with `--long-prefill-token-threshold` at 1024, which was then a manual alternate (the last card's profile used 2048; v1.25.0 records 1024 with the R8 override) — see [the kit](../patches/ds41tokencache/README.md) and FIXLOG 48 |
| Arrival TTFT of a NEW short chat beside any deep prefill | **~2 s with the boost off; ~15–20 s at the shipped boost**, which holds prefill three steps in four while a >=32K fill is in flight, so a small request queues behind it. That is the boost's second price and it is deliberate. A session resumed with a large cold context pays its own prefill first — see the cold-start row |
| Decode beside a deep prefill | **~15–20 tok/s** per stream with a **~0.9 s worst gap** when no large fill is in flight. **With a >=32K fill in flight the streaming chat drops to about 2 s per token** (measured 48 ms → ~2.05 s median, 2.8 s worst) until it lands: that is what buys a cold start in two minutes instead of twelve |
| KV reservation / pool | **~4.8 GiB** → **~5.2M tokens (~5.0× at 1M)** at the shipped 2048 step budget — sized for headroom under load, not for the largest possible figure (see [The prefill step budget](ARCHITECTURE.md#the-prefill-step-budget-is-the-memory-lever)) |
| Engram drain-sync | deleted by the **launcher-installed** host-hash kit: ~8% → **~2%** of worker wall-time |
| Quality | clean across the acceptance gates (FIXLOG 21/22) |

(Figures are single-boot point estimates; boot-to-boot variance a few percent.
`MAX_NUM_SEQS=16` extends the aggregate ladder but costs fill-time headroom;
the last card's profile used 8, and v1.25.0 ships 12. The
**capacity overlay** is a two-file patch the bootstrap installs before the
boot gate: stock KV accounting charges every request the worst-case span
of all its sliding-window groups; the overlay charges each request its
window+lookahead and the unsettled batches once — which is why the same
reservation reports a larger pool. FIXLOG failure mode 15.)

## Comparison with other V4.1-Flash recipes

Every figure in the other rows is **other people's published number**,
read from the linked repository — not measured here, and not comparable
cell for cell (checkpoint, weight format, engine and transport all
differ). The landscape's shape, not a claim to a win:

| Recipe | Engine | TP | Image | KV pool | Context |
|---|---|---|---|---|---|
| **This one** | vLLM (b12x fork), native weights | **3** | **public Docker Hub, digest-pinned** | **~5.1M** | **1M** |
| [MiaAI-Lab](https://github.com/MiaAI-Lab/DeepSeek-v4.1-Flash-DGX-Sparks) | SGLang | 3 (a 4-node line too) | SGLang base pinned by digest + local overlay | 750K (TP3) | 256K (TP3) |
| [christopherowen/spark-ds41f](https://github.com/christopherowen/spark-ds41f) | vLLM (custom fork) | 3 or 4 | built from the repo | 1.3M–5.5M (TP3) – 11.6M (TP4) | 256K (TP3, 4k) / 1M (TP3, TP4) |
| [tonyd2wild](https://github.com/tonyd2wild/DeepSeek-V4.1-Flash-TP2-and-TP4-DGX-Sparks) | TensorFold (a Zig engine); older vLLM lanes | 2 or 4 | built from source | 1.05M (TP2) – 29M positions | 300K – 1M |

Two things this recipe does differently from all three: the engine image
is **public** — pull it by digest and the boot is reproducible — and the
shape is three nodes on a RoCE triangle rather than a ring of four.

## Upstream's own 3-node recipe

The image's project ships
`recipes/3x-spark-cluster/deepseek-v4.1-flash.yaml` — the same model,
image lineage and triangle, as a YAML for their cluster runner
(`cluster_only: true`, no acceptance gates of its own). Where the two
differ:

| knob | this recipe | upstream 3-node |
|---|---|---|
| `--kv-cache-memory-bytes` | `4.8g` | `0.5g` |
| `--gpu-memory-utilization` | `0.85` | `0.87` |
| `--max-num-seqs` | `12` (shipped) | `2` |
| `--max-num-batched-tokens` | `2048` (shipped) | `4096` |
| `--max-model-len` | `1048576` | `auto` |
| speculative decode | dspark k=3 | dspark, 7 tokens |
| `--load-format` | `b12x` | `b12x` |
| linear / attention backend | unset — the engine's policy, gated | pinned `b12x` ×3 |

Two rows are the thesis: upstream asks for ~10× less KV and 6× fewer
sequences (2 vs 12) — a speed-shaped lane; this recipe asks for a large pool and a
pinned 1M context, with the drafter kept on top of the
pool. Leaving the dense and attention backends unset is deliberate — the
engine's own policy is what gate 8 audits; the MoE backend is the one
exception (pinned `b12x` with the kill switch, whose safety condition the
same gate asserts).
