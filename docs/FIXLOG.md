# FIXLOG — 2.0.0

Findings from building the 2.0.0 layer on the reference stack. The 1.x fix log
is in the repository's 1.x history; this file records the changes and traps
specific to the reference move.

1. **One renderer tokenizer thread.** Five simultaneous 1M requests exceed the
   2 GiB steady guard during tokenization when the renderer runs more than one
   worker. `--renderer-num-workers 1` in the launch arguments bounds the peak and
   lets the 5×1M wave pass. A renderer setting in a sizing block alone was not
   enough; the flag must be in the launch arguments.
2. **Full 1M on the 4 KiB kernel.** The reference's `tp3-triangle` default uses
   the 64 KiB kernel and memory saver. The layer overrides the kernel release,
   page size and memory-saver flag and sets the full 1M/16-sequence sizing; the
   kernel release is recorded as `7.0.0-1027-nvidia` with 4096-byte pages.
3. **Guards 3/2.** The startup guard is 3 GiB and the steady guard is 2 GiB on
   every node. The guard acts on host available memory; a kill can happen even
   when the KV pool is not full. The five-1M wave is the gate that catches a
   tokenizer peak; a single 1M request does not.
4. **The reasoning field is `reasoning`.** The reference returns thinking in
   `reasoning` (not `reasoning_content`); a client reading only the latter may
   treat a thinking-on response as empty. Streaming emits reasoning deltas
   before content.
5. **A 32-token needle answer ends inside thinking.** Long-context needle
   probes need a `max_tokens` large enough for the default reasoning plus the
   answer; 32 tokens truncated the answer before it started. The recipe's
   needles use 128 tokens at the prompt threshold.
6. **Image IDs differ across nodes; content does not.** A locally built image
   carries different IDs per Docker store. The content check compares the root
   layer list, runtime config and vLLM tree; an image-ID difference alone is not
   a content difference.
7. **Clean reference checkout.** Build and start require a clean reference
   checkout; copying configs from macOS can leave AppleDouble `._*` files in
   `config/`. Use `COPYFILE_DISABLE=1` for the copy or remove the `._*` files;
   the reference's clean-repo check is strict.
8. **Shape changes and the running engine.** `cluster start` treats a shape
   change as a refusal unless `--change-shape` is passed; `--replace` only
   replaces the profile's own container. A different serving container on the
   GPUs is reported and must be stopped by its own profile.
9. **Config drift, not a benchmarked shape.** The layer's overlay removes the
   reference shape's benchmark requirement, so a start reports a
   qualified-config-drift warning rather than refusing. `--unqualified-shape`
   is accepted and harmless here, but it is not required for this layer. It
   does not mean the engine is untested; it means the shape is not the
   reference's release-qualified default.
10. **Name and surface.** The layer keeps the container `ds41-flash-tp3`, port
    `8600` and the three aliases. The 1.x `config/cluster.env` image pin and
    launcher are not compatible with this stack; do not mix them in one boot.
