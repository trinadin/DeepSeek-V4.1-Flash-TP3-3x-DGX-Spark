# ds41-w3 — the coded expert-scales overlay (weights-side memory back)

The shipped overlay for this recipe's pinned image (`DS41_W3=1` default; `0`
runs stock): five Python kernel files
copied over the b12x MoE shared-kernel directory at boot
(`flashinfer/experimental/b12x/moe/_shared/kernels/`), plus four loader-side
files on `PYTHONPATH` that build the coded plane those kernels read. It packs
the MoE expert scales into a coded form on load — **buying back roughly 2.5 GiB
per rank of weights-side memory at stock-equivalent quality and speed**
(a full adoption battery (capability, degeneration, arithmetic, copy-fidelity, NaN); rollback = set `DS41_W3=0`).

## Why it matters on this hardware

GB10 is unified-memory: weights-side savings are host-memory savings.
On the stack this recipe ships without this overlay, four concurrent deep
fills exhausted headroom and a watch on free memory stopped the lane (the
docs/ARCHITECTURE.md's memory section). With the overlay armed, the same class of
shapes rides a materially wider margin — eight concurrent deep fills
complete end to end. **This kit is what keeps the lane up under load, by
leaving it that margin.**

## What it changes

Five kernel files are copied verbatim, with four loader-side files mounted and
put on `PYTHONPATH` (all nine md5-pinned in `OVERLAY-MD5`):

| file | role |
|---|---|
| `dynamic.py` | the fused routed low-precision MoE dynamic kernel (coded-scale paths) |
| `w4a8_phase1.py` / `w4a8_phase2.py` | the two-phase W4A8 expert paths |
| `tiny_decode.py` | the small-batch decode path (unchanged clamp semantics) |
| `w3_coded_common.py` | the shared coded-scale primitives |
| `w3_runtime.py` | loader hook: builds the coded plane the kernels read |
| `ds41spec/coded_sfb.py` | the lossless E8M0 grid ↔ coded-plane codec |
| `ds41spec/coded_plane.py` | the loader-side `[codes \|\| bases]` buffer builder |
| `engine-hook/sitecustomize.py` | imports the runtime at interpreter start |

No scheduler files, no engine patches, no config — the overlay touches only
the MoE kernel layer and its loader hook. The five kernel files import only
the image's own cutlass/b12x/CUDA-binding packages (no new dependency);
`python3 -m py_compile` clean. The loader-side codec uses Python + torch;
`sitecustomize.py` itself is stdlib-only, but importing `w3_runtime` pulls
torch (the image already loads torch for every engine process).

## Safety

- **Install is a copy + hook, md5-pinned**: the launcher refuses a half-staged
  kit (`ABSENT` checks for the five kernel files and the four loader-side
  files), copies the kernels and puts `engine-hook/` and the kit root on
  `PYTHONPATH`; `OVERLAY-MD5` lets any reader verify their staged copy.
- **Load-time self-check**: the hook decodes the coded plane it builds and
  compares it byte-for-byte with the stock swizzle for every expert before
  the engine uses it; the engine log carries `[ds41-w3] self-check PASS` and
  a mismatch refuses the load instead of serving corrupted output.
- **Quality gates at adoption**: capability, degeneration, arithmetic,
  copy-fidelity, NaN — clean, plus the corruption battery.
- **The knob is fail-closed**: `DS41_W3` defaults to `1` (the measured
  posture); `DS41_W3=0` skips the copy entirely and the engine runs the
  stock kernel files — byte-stock behavior.

## Verify / apply manually (inside the container)

```sh
cd /path/to/this/kit
md5sum -c OVERLAY-MD5   # the launcher runs this at boot; on macOS, compare
                        # `md5 -r "$(awk '{print $2}' OVERLAY-MD5)"` by eye
                        # (md5 -r prints digests, it does not compare)
# manually:
# cp <the five files> /usr/local/lib/python3.12/dist-packages/flashinfer/experimental/b12x/moe/_shared/kernels/
# The manual path must use the literal value DS41_W3=1: the five kernel files
# use the older non-zero spelling, while the hook is strict, so `true`/`01`
# would arm the kernels without building their coded plane.
```

Measured on this hardware class: ~2.5 GiB/rank of weights-side memory
returned; expert-path speed stock-equivalent; the memory story is the
entire point. See the docs/ARCHITECTURE.md's memory section for the headroom results
with the overlay armed.
