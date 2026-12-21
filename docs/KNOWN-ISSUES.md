# Known issues and limits

- **No registry image.** `spark-ds41f:1214` is built locally from the pinned
  reference; there is no pullable digest. The build is native and can take
  time. Image IDs differ by Docker store even when content matches; use the
  reference content check.
- **Kernel warning, not a hard exact-match gate.** The layer was validated on
  kernel `7.0.0-1027-nvidia` with 4096-byte pages. The reference warns on a
  uniform kernel release/page mismatch and refuses a start when the three
  nodes differ in kernel or page size. A uniform 64 KiB node is a warning on
  this check, not a hard refusal, but it is not the validated path.
- **Config drift, not a benchmarked shape.** The full 1M / 16-sequence triangle
  on the 4 KiB kernel is config drift from the reference's qualified
  `tp3-triangle` profile and prints a qualified-config-drift warning at start.
  `--unqualified-shape` is accepted and harmless, but the layer's overlay
  removes the shape's benchmark requirement, so the flag is not required for
  this layer. The reference's own release benchmark is for its default shape.
- **Three nodes only.** The layer is the three-node triangle; other reference
  shapes are not covered by this recipe's validation.
- **The 2 GiB-class headroom is not a promise.** The worst available-memory
  reading in the validation was about 2.1 GiB. A different kernel, background
  load, prompt mix or tokenizer setting can move it. The steady guard is 2 GiB;
  a guard stop kills the rank and the deployment is down until restarted.
- **No automatic restore.** The reference does not run an out-of-band restore
  daemon here; after a reboot or guard stop, run
  `cluster start` again.
- **One renderer tokenizer worker.** Raising `--renderer-num-workers` may
  improve tokenization on many short prompts but can exceed the steady guard
  during five concurrent 1M requests. The validation only covers one worker.
- **Single paired comparison.** The new arm was measured in one validation run;
  the previous posture and the reference arm were re-measured in the paired
  baseline window. Price, concurrency and headroom are rounded, one-site
  readings, not a multi-seed statistical study. A different prompt, transport,
  sampling or thinking setting changes the results.
- **Cold first start is long.** The validation's ~84 s `API ready` / ~127 s
  `/v1/models` were warm-cache starts. A cold first start compiles kernels into
  the JIT cache and can take much longer; the reference warns up to about 45
  minutes. Later starts reuse the cache.
- **Text validation only.** The reference's multimodal fields are carried
  (`--limit-mm-per-prompt {"image":67}`, `--mm-processor-cache-gb 0`), but the
  2.0.0 gates do not re-test vision.
- **MoonMath 1214 is a community abliterated build.** Its behavior on unusual
  prompts differs from the upstream 1214 base; the recipe reports quality
  parity on the capability battery, MMLU-285 and the long-context/NaN gates,
  not a universal quality guarantee. The upstream base is a drop-in
  alternative.
- **Exposure.** The reference HTTP endpoint is unauthenticated. Put it behind
  the site's own gateway if it is reachable beyond a trusted network.
- **No network relay measured.** The price and long-context numbers are direct
  loopback to port 8600; a user-facing relay or gateway adds its own transport
  cost.
- **1.x files remain.** The old b12x launcher, kits, `config/cluster.env` and
  helper tools are retained for history. Mixing them with the 2.0.0 reference
  stack in one boot is not supported; see [`DECISIONS.md`](DECISIONS.md) and
  [`OPERATIONS.md`](OPERATIONS.md).
- **Reference pin drift.** The layer is pinned to one reference commit and one
  vLLM commit. Updating either is a new validation: rebuild, re-run the suite,
  capability, long-context, concurrency, headroom and price gates.
