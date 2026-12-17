# ds41trim — hand the front end's freed pages back

**What it fixes.** On a unified-memory box the process that grows is the **API server**, not
the engine. Every long chat makes it build a tokenizer working set of several vectors per
token; when the answer is done those pages are freed, but the C library keeps them, and
nothing returns them to the kernel until the process exits. A day of long conversations
therefore ratchets the front end by a GiB or more while the box's margin is a few hundred
MiB, and the out-of-memory killer takes the front end — the process the user is talking to —
rather than the engine.

**What it does.** Two files in the container's site-packages, no source patching. A `.pth`
line makes `site` import the module in every Python process of the container; the module
starts one daemon thread only when `os.getpid() == 1`, which in this stack is the API server
(the engine core and the TP workers are its children and do nothing).

The thread polls the engine's own `vllm:num_requests_running` from the in-process metrics
registry — no HTTP, no request-path change — and:

- **idle path:** after `DS41_TRIM_IDLE_POLLS × DS41_TRIM_POLL_S` seconds at zero running
  requests (default 30 s), call `malloc_trim(0)` once and log the MiB returned;
- **forced path** (`DS41_TRIM_FORCE_S > 0`): for a lane that never rests that long, also
  trim at most that often while at most `DS41_TRIM_FORCE_MAX_RUNNING` requests are in
  flight. This is the path that matters for an agent loop, whose turns arrive every few
  seconds.

Each line reports the MiB returned **and the milliseconds the allocator lock was held**, so
the latency claim is measured, not argued.

**What it costs.** Measured on a serving lane, five trims: 6–21 ms of allocator lock for
95-115 MiB returned, i.e. roughly **65-220 us per MiB**. At idle that is free by
construction (nothing is running). Beside traffic it is one decode step delayed by ~12 ms,
at most once per forced interval — 120 s in the shipped configuration.

**What it does not touch.** No request path, no engine file, no scheduler, no KV pool, no
sysctl, no image. The GPU prefix cache, the tokenizer piece cache and the page cache are
untouched: `malloc_trim` returns only pages the allocator has already freed. Measured
effect on price: a solo 350K-token fill 85.5 s against 85.5 s (1.00x), a single-stream
card 1.03× and 0.97× on two arms, quality gate 14/14.

**What it measured (two boots in the same paired test, the same requests in the same order).**

| head | without | with |
|---|---|---|
| front end at rest after the load cycle | about 1,860 MiB | **about 1,520** |
| all engine processes at rest | about 8,300 MiB | **about 7,970** |
| the box's available memory at rest | about 2,130 MiB | **about 2,470** |
| dead pages returned over the test | — | **about 1,720 MiB in seven trims** |

**Install.**

```sh
python3 install.py --apply          # module + .pth into site-packages
python3 golden_test.py              # must print golden: PASS
python3 install.py --apply --uninstall
```

The launcher does both at container start, gated by `DS41_TRIM` (shipped `1`; `0` disables),
and the boot dies if either fails. The golden test warns — and does not fail — when the
allocator has no `malloc_trim` (jemalloc, mimalloc): there the kit is inert and the
allocator's own decay does the work.

**Limits.** glibc only. It cannot help a process whose memory is *live* rather than freed —
if the front end grows because something is retained per chat, this only returns the pages
around it. And `malloc_trim` is a mitigation, not a fix: the structural answers are to keep
the working set smaller (a tokenizer cache) or move it off the box with the least to spare.
