# Benchmarks

**Current v2.21.1 numbers are in the README's Performance table.** The
sections below are the 2.1.0 memory-layer benchmark report kept as history;
the scoring method and comparisons were not re-run for v2.21.1. The latest
speed runs measured c1/c4/c8/c12 about 65 / 225 / 410 / 529 tok/s; the
high-concurrency cells varied between boots: c16 about 587–648 tok/s (median
645–648), c32 about 727–830 (median 756–845; the second boot's three reps
760/666/756 were all below its 0.97 mean floor), c64 about 932–984 (median
930–1001). 1M decode was about 84 tok/s after about 159 s; prefill was about
8.3K@64K and 7.9K@940K. See the changelog and validation note for the speed
variance.


The 2.1.0 numbers below are from the memory-layer validation run on
three DGX Spark GB10 nodes (stock 4 KiB kernel, 200G RoCE triangle), measured
through a direct loopback connection to the serving port. The previous-release
baseline and the reference comparison come from the paired baseline window run
before it, on the same prompt, harness and sampling. All numbers are rounded;
the comparison is paired, not a multi-seed guarantee. The 1.26.0 README carried
no new speed card, so the previous-b12x column is the 1.26.0 posture
re-measured in that paired window.

## Decode price

Workload: one matched prose prompt, thinking off, 200 output tokens per stream,
three repetitions per cell, mean aggregate decode over all streams. The same
prompt, harness and sampling were used for the previous b12x posture, the
reference arm and the new arm.

| streams | this release (vLLM 0.35 reference) | previous b12x posture (paired baseline) | ratio |
|---:|---:|---:|---:|
| 1 | ~70 tok/s | ~47 tok/s | ~1.5× |
| 4 | ~225 tok/s | ~100 tok/s | ~2.2× |
| 8 | ~400 tok/s | ~116 tok/s | ~3.4× |

The reference arm in the same paired window read about 70 / 226 / 400 tok/s;
the new arm tracked it within a few tenths of a percent (about 1.00× at
c1/c4/c8). The restored memory layer, trim and valve did not cost decode
throughput.

Every repetition completed with all streams valid. The layer also
matches the reference release's own decode measurements, so the gain comes
from the engine/kernel move, not from lowering the served shape.

## Long context and concurrency

- **Sequential 1M needles** — three prompts at about 1.04M prompt tokens;
  all three secrets found; walls about 84–157 s (carried from the reference
  adoption run; not re-run in the memory-layer validation).
- **Five simultaneous full-1M requests** — 5/5 secrets found; walls about
  146–473 s in the memory-layer validation.
- **Sixteen simultaneous ~335K requests** — 16/16 secrets found; walls about
  31–399 s in the memory-layer validation.
- **KV capacity** — 5,485,052 tokens at the 1M context, 5.23× one full request.
- **Memory** — in the 2.1.0 memory-layer run the head recorder took about 240
  samples of `MemAvailable`; the trough was about **2.3 GiB**, above the 2 GiB
  warning line. Before the tests, after the four-request burst, after 5×1M,
  after 16×335K and after the full battery the head read roughly 3.9, 3.8,
  3.6, 3.6 and 3.6 GiB available. The 4×200K burst's own trough was about
  2.8 GiB. No guard warning, no guard kill and no OOM; the engine was alive at
  the end. Six forced API-server trims returned about half a gigabyte in
  total; at about 0.7 GiB true headroom the valve dropped clean cache and
  recovered about 1.3 GiB. The earlier reference-adoption run (no layer,
  guards 3/2) had an available-memory trough of about 2.1 GiB.
- **Startup** — in the memory-layer validation's warm-cache start, `cluster
  start` recorded `API ready` at about 80 s and `/v1/models` at about two
  minutes. A cold first start compiles kernels into the JIT cache and can take
  much longer (the reference warns up to about 45 minutes); later starts reuse
  the cache.

The old 2 GiB steady guard was the binding limit for tokenizer memory, not for
the KV pool: with more than one renderer tokenizer worker, the five 1M request
wave exceeded that guard during tokenization; one worker kept the trough above
it. The deployment keeps `--renderer-num-workers 1`; the steady guard is now
1 GiB with a 2 GiB warning line, and the memory layer adds admission and trim.
Eight renderer workers were not retested under the new guard.

## Quality

- Reference release suite: **103 passed, 0 failed, 31 declared deselects**
  (28 upstream-declared, 3 recipe-declared).
- Capability battery: **14/14** checks.
- Regression comparison against the clean baseline: no refusal or empty
  regression.
- Long context: **3/3** 1M needles.
- Knowledge: **MMLU-285, 285/285** on both the clean and candidate runs; the
  paired confidence interval spans parity.
- NaN gate and constrained determinism (three repeats identical): pass.
- Memory-layer run: the official suite, live protocol, capability, quality
  compare, NaN, the four-request burst, 5×1M, 16×335K and price were re-run;
  V4 sequential needles, determinism and MMLU were carried from the reference
  adoption run on the same image, model and engine arguments.

The full gate list and evidence structure are in [`VALIDATION.md`](VALIDATION.md).

## How to reproduce

1. Bring the reference layer up as described in the README.
2. For the price cells, use paired request cards: the same prompt,
   thinking off, 200 output tokens, three repetitions; take the mean aggregate
   decode over all streams.
3. For long context, place a random secret deep in a prompt whose tokenized
   length is about 1M (or ~335K for the concurrency wave), ask for it with
   `max_tokens` high enough for the model's default reasoning, and check the
   answer contains the secret.
4. Record `/metrics` and `/proc/meminfo` before and after each phase, and
   sample `MemAvailable` from a silent process on the head. Report the trough
   and the phase readings; a single start-of-run reading hides the margin.

The recipe does not ship the benchmark harnesses; the numbers above are
reported so that a reader can compare a re-run against a known posture. A
different prompt distribution, thinking setting, transport or sampling will
move the numbers.

## 2.2.1 guarded copy-draft run

The 2.2.1 stability gate measured c1/c4/c8 about **70/226/398 tok/s** and
c16/c32/c64 about **592/809/1,053 tok/s**; a single 1M-context decode was
about **73 tok/s** at a ~169 s first token. V1 14/14, V2/V3 PASS, live
protocol, NaN, 4×200K 4/4, 5×1M 5/5 and 16×335K 16/16 passed; no engine OOM
or memguard kill. The c64 gate now completes three repetitions. The numbers
are rounded; the full price method is above.

## 2.2.0 concurrency and memory run

The 64-sequence run measured about **595 / 800 / 1,050 tok/s at 16 / 32 / 64
streams**, with c1/c4/c8 ~70/~225/~400 unchanged within about 1% of the
16-sequence run. A single 1M-context request (~1.04M prompt + 512 generated,
cold) measured about **72–77 tok/s** and a **~170 s** first token (~6.1K prefill
tok/s). Quality gates: V1 14/14, V2/V3 PASS, live protocol, NaN; 4×200K 4/4,
5×1M 5/5, 16×335K 16/16; no engine OOM or guard kill. Memory: six 2 GiB warning
entries, four valve drops (lowest true headroom about 660 MiB; about 1.5 GiB
recovered), forced trims at 16 and 64 running, API RSS about 2.2 GiB. The
64-sequence cap and 16,384 batch were startup-memory-limited (about 1.5–2.1
GiB at the 2 GiB startup guard). The MMLU/determinism and official-suite
103/0/31 evidence is carried from the same image/model on the earlier run.
