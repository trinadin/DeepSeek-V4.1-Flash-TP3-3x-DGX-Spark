# Image and upstream provenance

## Reference pin

| item | value |
|---|---|
| project | [`christopherowen/spark-ds41f`](https://github.com/christopherowen/spark-ds41f) |
| commit | `c815a3bfd1a6c8ed496761c0a0fb7848f5e63409` |
| image | `spark-ds41f:exp-candidate-88-performance-r9e` |
| upstream vLLM | canonical `vllm-project/vllm` 0.35, `f07ca06331e1` |
| patches | candidate88 performance series carried by the reference |
| kernel | `7.0.0-1027-nvidia`, 4096-byte pages |
| license | Apache-2.0 (reference and vLLM) |

The layer does not rebuild vLLM itself. It inherits the reference's image
build, labels and runtime; the only image-affecting change is the layer's
`config/serving-reference-1m-4k.local.json`, which selects the model, shape,
kernel and serve arguments but does not add source patches.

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
image is named `spark-ds41f:exp-candidate-88-performance-r9e`. It is **not** published to a registry;
there is no pullable digest for 2.1.0. A node's `docker image inspect` ID
therefore depends on the node's Docker store: the image IDs can differ between
nodes even when the content is identical.

The reference's content checks compare the root filesystem layer list, the
runtime configuration and the vLLM source tree across nodes, not the local
image ID. A content mismatch is a real difference; an image-ID difference on an
imported or locally built image is not, by itself, a content difference.

## Why no registry pin

The previous 1.x release pinned a public b12x image tag and digest because the
b12x project published one. The reference project builds `spark-ds41f:exp-candidate-88-performance-r9e`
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
