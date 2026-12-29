# Image and upstream provenance

## Reference pin

| item | value |
|---|---|
| project | [`trinadin/spark-ds41f`](https://github.com/trinadin/spark-ds41f) (the build's `org.opencontainers.image.source` label still names the canonical `christopherowen/spark-ds41f`) |
| commit | `c39c477786ca4b5622149470710f5c1126ecaf29` |
| release | `spark-ds41f:exp-v116-r1` |
| upstream vLLM | canonical `vllm-project/vllm` 0.35, `f07ca06331e1` |
| patches | 44 thin seam patches carried by the reference |
| kernel | `7.0.0-1027-nvidia`, 4096-byte pages |
| license | Apache-2.0 (reference and vLLM) |

The layer does not rebuild vLLM itself. It inherits the reference's image
build, labels and runtime. This pin is the 1221 source at
`c39c477786ca4b5622149470710f5c1126ecaf29` (the `v116-correctness` branch of
`trinadin/spark-ds41f`): five engine backports total on top of `christopherowen`
1221 (see ARCHITECTURE). The layer's `config/serving-reference-1m-4k.local.json`
still selects the model, shape, kernel and serve arguments.

## Build

The reference builds a local image on the head from the pinned checkout:

```sh
bin/spark build prepare
bin/spark --cluster-config config/serving-reference-1m-4k.local.json build image --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster sync --apply
```

`build prepare` resolves the reference's pinned source and build context;
`build image --apply` runs the native build on the head; `cluster sync
--apply` distributes the resulting image and checkout to the two workers. The
image is named `spark-ds41f:exp-v116-r1`. It is **not** published to a registry;
there is no pullable digest for 2.17.0. A node's `docker image inspect` ID
therefore depends on the node's Docker store: the image IDs can differ between
nodes even when the content is identical.

The reference's content checks compare the root filesystem layer list, the
runtime configuration and the vLLM source tree across nodes, not the local
image ID. A content mismatch is a real difference; an image-ID difference on an
imported or locally built image is not, by itself, a content difference.

## Why no registry pin

The previous 1.x release pinned a public b12x image tag and digest because the
b12x project published one. The reference project builds `spark-ds41f:exp-v116-r1`
locally from its pinned source; there is no registry image to pin. The
reference's build and content checks replace the registry digest as the
identity check. If a site chooses to publish or mirror the built image, re-check
the reference's content identity after the import; do not substitute an image
ID check for the content check.

## Build prerequisites

The reference's build expects:

- DGX OS / driver / CUDA matching the reference release's requirements;
- Docker with the NVIDIA runtime;
- enough disk for the build context and image (the reference's setup guide
  gives the current minimum);
- network access only for the source/model fetch during the build; the run
  itself reads the model from local disk.

The build is a native build, not a package pull; allow time for it on first
use. Once the image content is on all three nodes, later starts reuse it.

## Old 1.x image

The 1.x path used `eugr/spark-vllm-b12x:nightly-20261015`, a public b12x image
built on an earlier vLLM development lineage. It remains referenced by the
archived v1.26.0 `cluster.env` and `launch/` files; those files are not
in the 2.1.x tree. The image is not used by 2.1.x.
The two image lineages are not interchangeable: the 2.1.0 reference stack has
its own DSpark adaptive verification, TileLang kernels, memory guards and
launch schema.
