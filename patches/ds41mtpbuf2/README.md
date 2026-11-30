# ds41mtpbuf2 — skip the unused DSpark MTP hidden buffer

DSpark drafts from the target model's auxiliary hidden states. The engine
still allocates a target-side MTP hidden buffer, sized
`max_num_batched_tokens × hc_mult × hidden_size`, for the inherited
`get_mtp_target_hidden_states()` accessor; with DSpark the accessor returns
`None`, so the buffer is never consumed. At the shipped 4096-token budget,
`hc_mult=4` and `hidden_size=5120` in bf16, that is

```text
4096 × 4 × 5120 × 2 B = 167,772,160 B = 160 MiB per rank
```

Skipping the allocation alone is not enough: the model runner calls the
accessor on every speculator path and slices the result. This kit therefore
makes two source changes:

1. `vllm/models/deepseek_v4_1/nvidia/model.py` — do not allocate the buffer
   when the speculative method is DSpark.
2. `vllm/v1/worker/gpu/model_runner.py` — when the accessor returns `None`,
   use the collapsed target hidden states at the three accessor sites
   (the start-up dummy propose, the boundary capture, and decode). This is
   upstream 0.34's `get_drafter_hidden_states` fallback shape.

DSpark ignores `last_hidden_states` when the target's auxiliary states are
present, so the fallback is the unused branch on this path.

## What it buys

**160 MiB per box less allocated memory** (480 MiB across the three-box
lane), at no expected change to speed or quality. The buffer was a
persistent tensor; the arithmetic is source-exact. A single boot cannot
prove a `MemAvailable` step because fresh boots of the same bytes vary by
several hundred MiB; treat it as allocation removed, not as a measured
free-memory gain.

## Apply / revert

The launcher installs the kit after the boot gate when `DS41_MTPBUF2=1`
(the shipped default). Manual use inside the container:

```sh
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --apply
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --verify --expect patched
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --revert
```

The kit pins **both directions**: the pristine and patched bytes of each
target; a foreign tree is refused; revert is byte-exact; stale bytecode is
evicted. `golden_test.py` runs in-container before apply and proves the
lifecycle and the three fallback guards without torch or a GPU.

## Knob

`DS41_MTPBUF2=1` (shipped) installs the patch; `DS41_MTPBUF2=0` leaves the
stock allocation and the stock runner in place. The switch is the only
control; the runner fallback is part of the patched state.
