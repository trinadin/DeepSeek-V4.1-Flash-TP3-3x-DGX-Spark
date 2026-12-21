# Validation

The 2.0.0 gate was declared before the run and graded from the run's records.
The table lists every gate and its result. Numbers are rounded; the full price
method is in [`BENCHMARKS.md`](BENCHMARKS.md).

## Environment

- Three DGX Spark GB10 nodes, tensor parallel 3, 200G RoCE triangle.
- Kernel `7.0.0-1027-nvidia`, page size 4096, on all three nodes.
- Reference `spark-ds41f:1214`, built from `christopherowen/spark-ds41f` at
  `cba3ceef871fff45c754eecf157fbbf11ce24943`; identical image content on all
  three nodes. Two image IDs appeared across the three nodes; image IDs can
  differ between Docker stores although the content matches.
- Full MoonMath 1214 checkpoint on all three nodes.

## Gate results

| area | gate | result |
|---|---|---|
| preflight | three-node content identity, reference checkout at the pin, model present, full MoonMath | pass |
| start | start through the reference CLI; guards 3/2 armed | pass; warm-cache start: `API ready` ~84 s, `/v1/models` ~127 s |
| surface | container `ds41-flash-tp3`, port 8600; aliases `uncensored`, `main`, `deepseek-v4.1-flash`; max context 1,048,576; sampling defaults 1.0/1.0; renderer 1 | pass |
| capacity | KV `kv_cache_size_tokens=5485052`, `kv_cache_max_concurrency≈5.23`; 16 sequences | pass |
| official suite | reference `test_deepseek_v41.py`: 103 passed, 0 failed, 31 declared deselects (28 reference, 3 recipe) | pass |
| live protocol | base tokenize/chat, mid-system behavior, numeric effort, reserved literal, sampling defaults | all checks true |
| capability | 14/14 checks | pass |
| regression | quality comparison and refusal/empty check | pass; refusal 0.0, empty 0.0 |
| long context | three sequential ~1M needles | 3/3 found |
| NaN | sampled NaN gate | pass |
| knowledge | MMLU-285 clean and candidate | 285/285, 285/285; parity |
| determinism | identical constrained outputs across three repeats; batch/sequential equivalence | pass |
| concurrency | five simultaneous full-1M requests; sixteen simultaneous ~335K requests | 5/5, 16/16 |
| headroom | head `MemAvailable` recorder; guard state; post-test tail | trough ~2.1 GiB; no guard trip; no OOM; engine alive |
| price | c1, c4, c8 paired cells, 3 reps, thinking off, 200 output tokens | ~70 / ~225 / ~400 tok/s; ~1.5× / ~2.2× / ~3.4× the previous b12x posture (paired baseline) |
| close | after the run the layer remained serving; health 200; aliases; endpoint; engine alive | pass |

## What each gate means

- **Official suite.** The reference release's test suite runs in a one-off
  container while the deployment is down. The recipe declares three `<ref>`
  grounding-token cases — `<ref>-arguments`, `<ref>-arguments_key`,
  `<ref>-double_encoded`. The reference 1214 rule keeps the eight grounding
  spellings special in assistant tool-call arguments while the upstream tests
  expect plain text; the layer itself adds no tokenizer patch. They are
  declared alongside the 28 upstream deselects, and the deselect provenance is
  recorded with the run.
- **Live protocol.** A small set of requests checks tokenization, ordinary chat,
  mid-system placement, numeric effort rendering, reserved literal handling and
  the generation defaults.
- **Capability battery.** Fourteen short checks cover non-garbage output, strict
  JSON, tool calls, arithmetic, copy fidelity, instruction following, two-key
  JSON, short knowledge, multi-turn recall, refusal-free behavior, non-degenerate
  long output and two-step arithmetic.
- **Regression comparison.** The candidate's capability battery and refusal/empty
  counts are compared with the clean baseline; a refusal or empty-response
  regression fails the gate.
- **Long context.** A random secret is embedded deep in a prompt of about
  1.04M tokens and the model must return it. The needle budget must be high
  enough for the model's default reasoning; 32 tokens truncates the answer
  before it starts.
- **Concurrency.** Five independent ~1M prompts and sixteen independent ~335K
  prompts are issued at once; every secret must be found. This test is what
  fixes the tokenizer thread count: with more than one renderer worker the
  five-request wave exceeded the 2 GiB steady guard during tokenization.
- **Headroom.** A silent process on the head records `MemAvailable` every
  minute; the trough and the per-phase readings are reported. The guards act on
  host available memory, so a low single reading is a real gate, not noise.
- **Price.** The previous b12x posture, the reference arm and the 2.0.0 layer
  are measured on the same prompt, budget, sampling and harness; the previous
  posture and the reference arm were re-measured in the paired baseline window
  before the 2.0.0 validation run. Three reps per cell; all streams must
  complete and be non-error; the mean aggregate decode is reported. This is a
  paired comparison, not a sum over unrelated runs.

## Evidence and limits

- The comparison is a single paired run (new arm in the validation run;
  previous posture and reference arm re-measured in the paired baseline
  window), not a multi-seed or multi-day study. The price cells are rounded; a
  re-run should be compared against a known posture rather than against the
  rounded text alone.
- Text validation only. The reference's multimodal fields are carried but this
  recipe's gates do not re-test vision.
- The 2.0.0 layer is config drift from the reference's qualified `tp3-triangle`
  profile and prints a qualified-config-drift warning at start; the start's
  `--unqualified-shape` option is accepted but is not required for this
  overlay. The release benchmark for the reference's own 64 KiB triangle shape
  is a separate qualification.
- The validation did not exercise a network relay or a user-facing gateway; the
  price and long-context numbers are direct-loopback measurements.
- The raw files (per-request JSON, metrics, memory records, logs and verdict)
  are not shipped; the recipe publishes the rounded summary and the commands
  needed to reproduce the gates.
