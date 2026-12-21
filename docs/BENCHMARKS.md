# Benchmarks

The new-arm numbers below are from the 2.0.0 validation run on three DGX Spark
GB10 nodes (stock 4 KiB kernel, 200G RoCE triangle), measured through a direct
loopback connection to the serving port. The previous-release baseline and the
reference comparison come from the paired baseline window run before it, on
the same prompt, harness and sampling. All numbers are rounded; the comparison
is paired, not a multi-seed guarantee. The 1.26.0 README carried no new speed
card, so the previous-b12x column is the 1.26.0 posture re-measured in that
paired window.

## Decode price

Workload: one matched prose prompt, thinking off, 200 output tokens per stream,
three repetitions per cell, mean aggregate decode over all streams. The same
prompt, harness and sampling were used for the previous b12x posture, the
reference arm and 2.0.0.

| streams | 2.0.0 (vLLM 0.35 reference) | previous b12x posture (paired baseline) | ratio |
|---:|---:|---:|---:|
| 1 | ~70 tok/s | ~47 tok/s | ~1.5× |
| 4 | ~225 tok/s | ~100 tok/s | ~2.2× |
| 8 | ~400 tok/s | ~116 tok/s | ~3.4× |

The reference arm in the same paired window read about 70 / 226 / 400 tok/s;
2.0.0 tracked it within a few tenths of a percent.

Every repetition completed with all streams valid. The 2.0.0 layer also
matches the reference release's own decode measurements, so the gain comes
from the engine/kernel move, not from lowering the served shape.

## Long context and concurrency

- **Sequential 1M needles** — three prompts at about 1.04M prompt tokens;
  all three secrets found; walls about 84–157 s.
- **Five simultaneous full-1M requests** — 5/5 secrets found; walls about
  86–411 s.
- **Sixteen simultaneous ~335K requests** — 16/16 secrets found; walls about
  31–395 s.
- **KV capacity** — 5,485,052 tokens at the 1M context, 5.23× one full request.
- **Memory** — the head recorder sampled about 450 times; the trough of available
  memory was about **2.1 GiB**. Before tests, after needles, after 5×1M, after
  16×335K and after the full battery the head read roughly 4.0, 3.4, 3.3, 3.3
  and 3.3 GiB available. No guard trip and no OOM; the engine was alive at the
  end.
- **Startup** — in the validation's warm-cache start, `cluster start` recorded
  `API ready` at about 84 s and `/v1/models` passed at about 127 s. A cold
  first start compiles kernels into the JIT cache and can take much longer
  (the reference warns up to about 45 minutes); later starts reuse the cache.

The 2 GiB steady guard was the binding limit for tokenizer memory, not for the
KV pool: with more than one renderer tokenizer worker, the five 1M request
wave exceeded the guard during tokenization; one worker kept the trough above
the guard. The deployment therefore sets `--renderer-num-workers 1`.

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
