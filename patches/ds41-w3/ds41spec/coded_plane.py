"""The loader-side coded plane: one uint8 buffer per phase, `codes || bases`.

Why one buffer and not two tensors: the tiny kernel already takes its scale plane as
**bytes** (`ptr(cutlass.Uint8, sfb13.view(torch.uint8))`, `tiny_decode.py:535`), and
`se_base` already carries the expert id. So a single allocation with a per-expert
stride of `codes_bytes + rows` needs *no new kernel argument* — the base plane is
reached as `se_base + codes_bytes + row`, and the kernel learns `codes_bytes` from its
compile-time config.

Layout per expert, `stride = nt*kt*512 + rows`:

    [ codes: nt*kt*256 uint16 (little-endian, low nibble = earliest K-block) ]
    [ bases: rows uint8 ]

which is exactly `ds41spec.coded_sfb.pack_coded` reshaped into bytes, with the
loader's own rotation and gate/up half mapping.

Every function here is pure torch and CPU-runnable; the GPU only ever reads the bytes.
"""
from __future__ import annotations

import torch

from ds41spec.coded_sfb import TILE_ROWS, WORDS_PER_TILE, pack_coded


class CodedPlane:
    """A coded scale plane plus the geometry a kernel config needs."""

    __slots__ = ("bytes", "rows", "k_dim", "n_tiles", "k_tiles", "codes_bytes",
                 "stride", "narrow_share", "zero_bytes")

    def __init__(self, buf: torch.Tensor, rows: int, k_dim: int) -> None:
        self.bytes = buf
        self.rows = rows
        self.k_dim = k_dim
        self.n_tiles = -(-rows // TILE_ROWS)
        self.k_tiles = -(-k_dim // 128)
        self.codes_bytes = self.n_tiles * self.k_tiles * WORDS_PER_TILE * 2
        self.stride = self.codes_bytes + rows

    # --- the config keys the kernel reads (see `tiny_decode.py`) -------------
    def config(self) -> dict:
        return {
            "coded_scales": True,
            "sfb_row_bytes": 2,
            "sfb_n8c_stride": 64,
            "sfb_tile_bytes": 512,
        }

    def codes_bytes_for(self, phase: int) -> dict:
        if phase not in (1, 2):
            raise ValueError("phase is 1 (w13) or 2 (w2)")
        return {f"sfb{phase}_codes_bytes": self.codes_bytes}

    def __repr__(self) -> str:
        return (f"CodedPlane(rows={self.rows}, k={self.k_dim}, "
                f"tiles={self.n_tiles}x{self.k_tiles}, "
                f"codes={self.codes_bytes}B, stride={self.stride}B)")


def build(scale: torch.Tensor, *, weight_E: int, rows: int, k_dim: int,
          row_rotation: int = 0, gated_half_rows: int | None = None,
          half_rows_pad: int = 0) -> CodedPlane:
    """`scale` [E, rows, k_dim/32] uint8 E8M0 -> one uint8 buffer of E*stride bytes.

    Mirrors `_e8m0_scale_to_w4a8_sfb_inplace`'s arguments so it can be dropped in at
    the same call site. Raises rather than clipping when a row spans more than 16
    exponents: a lossy plane would be a wrong-answer bug, not a memory win.
    """
    if scale.dim() != 3:
        raise ValueError(f"scale must be [E, rows, k/32], got {tuple(scale.shape)}")
    e, r, cols = scale.shape
    if e != weight_E or r != rows or cols != k_dim // 32:
        raise ValueError(
            f"scale shape {tuple(scale.shape)} does not match "
            f"E={weight_E}, rows={rows}, k/32={k_dim // 32}")

    if rows % TILE_ROWS:
        # the sfb geometry is tile-based; a tail would need the loader's own pad path
        raise ValueError(f"rows={rows} is not a multiple of {TILE_ROWS}: tail "
                         "handling is not implemented")

    codes, bases = pack_coded(scale, row_rotation=row_rotation,
                              half_rows=gated_half_rows,
                              half_rows_pad=half_rows_pad)
    nt, kt = rows // TILE_ROWS, cols // 4
    # [E, nt, kt, 256] uint16 -> bytes, and [E, rows] uint8 bases
    codes_bytes = codes.contiguous().view(torch.uint8).reshape(e, nt * kt * WORDS_PER_TILE * 2)
    buf = torch.cat([codes_bytes, bases.contiguous()], dim=1).contiguous()
    plane = CodedPlane(buf, rows, k_dim)
    assert buf.shape[1] == plane.stride, (buf.shape, plane.stride)
    return plane


def expand(plane: CodedPlane, expert: int) -> torch.Tensor:
    """Recover expert `expert`'s stock `sfb` words -- the loader-side round trip."""
    from ds41spec.coded_sfb import decode_tile

    row = plane.bytes[expert]
    codes = row[: plane.codes_bytes].view(torch.uint16).reshape(
        plane.n_tiles, plane.k_tiles, WORDS_PER_TILE)
    bases = row[plane.codes_bytes:]
    return decode_tile(codes, bases)
