"""The coded expert-scale plane for b12x's `sfb`, with the layout the kernels read.

Two facts from reading the kernel's staging path make this simple, and both matter:

1. `sfb` is `torch.int32 [E, nt, kt, 32, 8]` — i.e. **256 words per (nt, kt) tile**,
   which is exactly one word per output row, each word holding four consecutive
   K-blocks' scale bytes, LSB = the earliest K-block. The two 512-byte "halves"
   the staging routines copy are words 0-127 and 128-255 of that tile.
2. The image is **plain**: `byte[row*4 + kb] = sfb(expert, row, kt*4 + kb)` with no
   XOR swizzle, no padding, no reordering. So the whole plane is a reshape+permute
   of the logical E8M0 grid, and *one codec word maps onto exactly one sfb word*.

That is why a coded plane is a drop-in: same tile geometry, half the bytes, plus a
one-byte row base.

    logical grid   [E, N, KB]        uint8 exponents, one per 32 weights
    stock sfb      [E, N/256, KB/4, 256] int32      = grid.reshape(E, nt, 256, kt, 4)
                                                       .permute(0, 1, 3, 2, 4) as int32
    coded sfb      [E, N/256, KB/4, 256] uint16     = per row: nibbles of (e - base)
    bases          [E, N]            uint8          = per row: min over non-zero

Decode is integer only: `byte_i = base + ((code >> 4*i) & 0xF)`.

The engine's own codec takes the row minimum over **non-zero** exponents and
forces zero bytes to delta 0 (TP column padding). At TP3 `2304/3 = 768` exactly, so
no zero padding exists and the plain minimum is equivalent; this module implements
the non-zero rule anyway so it is correct at any TP.
"""
from __future__ import annotations

import torch

TILE_ROWS = 256           # rows per (nt, kt) sfb tile
WORDS_PER_TILE = 256      # one word per row
HALF_WORDS = 128          # the staging routines copy 128-word halves (512 B)


class ShapeMismatch(ValueError):
    pass


def _check(grid: torch.Tensor) -> tuple[int, int, int]:
    if grid.dtype != torch.uint8:
        raise ShapeMismatch(f"grid must be uint8 exponents, got {grid.dtype}")
    if grid.dim() != 3:
        raise ShapeMismatch(f"grid must be [E, N, KB], got {tuple(grid.shape)}")
    e, n, kb = grid.shape
    if n % TILE_ROWS:
        raise ShapeMismatch(f"N={n} is not a multiple of {TILE_ROWS}")
    if kb % 4:
        raise ShapeMismatch(f"KB={kb} is not a multiple of 4")
    return e, n, kb


def row_map(n: int, row_rotation: int = 0, half_rows: int | None = None,
            half_rows_pad: int = 0,
            device=None) -> tuple[torch.Tensor, torch.Tensor]:
    """Destination row -> (source row, in-bounds), exactly as the loader swizzle does.

    `_grid_to_w4a8_sfb_kernel` (`moe/fused_moe/_impl.py:4992-5053`) decomposes a
    destination byte offset into `kb = local & 3`, `row8 = (local>>2)&7`,
    `n32 = (local>>5)&31`, `kt`, `nt`, and forms `dest_row = nt*256 + n32*8 + row8`.
    Since `n32*8 + row8` is the flat row index within the tile, the source row is a
    pure permutation of the destination row -- with a rotation, and with a separate
    gate/up half mapping when the plane is half-padded.
    """
    dst = torch.arange(n, dtype=torch.int64, device=device)
    if half_rows_pad:
        if not half_rows:
            raise ValueError("half_rows_pad needs half_rows")
        is_gate = dst >= half_rows_pad
        half_dst = dst - torch.where(is_gate, torch.full_like(dst, half_rows_pad),
                                     torch.zeros_like(dst))
        base = row_rotation + torch.where(is_gate, torch.full_like(dst, half_rows),
                                          torch.zeros_like(dst))
        base = torch.where(base >= 2 * half_rows, base - 2 * half_rows, base)
        src = base + half_dst
        # The kernel wraps only the base, so a rotation that does not wrap can push
        # `src` past the grid; in practice the half-padded path is taken with
        # `row_rotation` 0 or `half_rows`. Mask rather than read out of bounds.
        ok = (dst < 2 * half_rows_pad) & (half_dst < half_rows) & (src < n)
    else:
        src = dst + row_rotation
        src = torch.where(src >= n, src - n, src)
        ok = dst < n
    return torch.where(ok, src, torch.zeros_like(src)), ok


def sfb_words_from_grid(grid: torch.Tensor, row_rotation: int = 0,
                        half_rows: int | None = None,
                        half_rows_pad: int = 0) -> torch.Tensor:
    """The stock resident `sfb` as int32 words, byte-identical to the kernels' view."""
    e, n, kb = _check(grid)
    nt, kt = n // TILE_ROWS, kb // 4
    src, ok = row_map(n, row_rotation, half_rows, half_rows_pad)
    # gather the source rows into destination order, zeroing out-of-bounds rows
    zero = torch.zeros((e, 1, kb), dtype=grid.dtype, device=grid.device)
    padded = torch.cat([grid, zero], dim=1)
    idx = torch.where(ok, src, torch.full_like(src, n))
    moved = padded[:, idx, :]
    tiles = moved.reshape(e, nt, TILE_ROWS, kt, 4).permute(0, 1, 3, 2, 4)
    return tiles.contiguous().view(torch.int32).reshape(e, nt, kt, WORDS_PER_TILE)


def _row_bases(grid: torch.Tensor) -> torch.Tensor:
    """Per-row base: the minimum over **non-zero** exponents, or 0 for an all-zero row.

    Masking zeros keeps TP column padding from dragging the base to 0 and inflating
    every delta (which would break the 4-bit span check). Inert at TP3.
    """
    e, n, kb = _check(grid)
    flat = grid.reshape(e * n, kb)
    nonzero = flat != 0
    big = torch.iinfo(torch.int16).max
    as16 = flat.to(torch.int16)
    masked = torch.where(nonzero, as16, torch.full_like(as16, big))
    base = masked.amin(dim=1)
    base = torch.where(base == big, torch.zeros_like(base), base)
    return base.to(torch.uint8).reshape(e, n)


def pack_coded(grid: torch.Tensor, row_rotation: int = 0,
               half_rows: int | None = None,
               half_rows_pad: int = 0) -> tuple[torch.Tensor, torch.Tensor]:
    """Pack the logical grid into `(codes, bases)` in the kernels' tile order.

    `codes` is uint16 `[E, nt, kt, 256]`, one code word per (row, kt), holding four
    deltas low-nibble-first. `bases` is uint8 `[E, N]`.
    """
    e, n, kb = _check(grid)
    if row_rotation or half_rows_pad:
        # pack in destination-row order: the codes must describe the rows the
        # kernel will read, not the rows the checkpoint stores
        src, ok = row_map(n, row_rotation, half_rows, half_rows_pad,
                          device=grid.device)
        zero = torch.zeros((e, 1, kb), dtype=grid.dtype, device=grid.device)
        padded = torch.cat([grid, zero], dim=1)
        idx = torch.where(ok, src, torch.full_like(src, n))
        grid = padded[:, idx, :]
    bases = _row_bases(grid)
    delta = grid.to(torch.int16) - bases.reshape(e, n, 1).to(torch.int16)
    # a zero exponent codes as delta 0 regardless of the row base
    delta = torch.where(grid == 0, torch.zeros_like(delta), delta)
    span = int(delta.clamp(min=0).max()) if delta.numel() else 0
    if span > 15:
        raise ValueError(f"a row's exponents span {span + 1} values; 4-bit codes hold 16")

    nt, kt = n // TILE_ROWS, kb // 4
    d = delta.clamp(min=0).reshape(e, nt, TILE_ROWS, kt, 4).permute(0, 1, 3, 2, 4)
    d = d.contiguous().to(torch.int32)
    codes = (
        (d[..., 0] & 0xF)
        | ((d[..., 1] & 0xF) << 4)
        | ((d[..., 2] & 0xF) << 8)
        | ((d[..., 3] & 0xF) << 12)
    ).to(torch.uint16)
    return codes.reshape(e, nt, kt, WORDS_PER_TILE), bases


def decode_tile(codes: torch.Tensor, bases: torch.Tensor) -> torch.Tensor:
    """Decode one expert's coded plane back to stock `sfb` int32 words.

    `codes` [nt, kt, 256] uint16, `bases` [N] uint8 -> int32 [nt, kt, 256].
    """
    nt, kt, words = codes.shape
    if words != WORDS_PER_TILE:
        raise ShapeMismatch(f"expected {WORDS_PER_TILE} words per tile, got {words}")
    n = nt * TILE_ROWS
    if bases.numel() != n:
        raise ShapeMismatch(f"expected {n} bases, got {bases.numel()}")

    b = bases.reshape(nt, TILE_ROWS).to(torch.int32).unsqueeze(1)      # [nt,1,256]
    c = codes.to(torch.int32).permute(0, 1, 2)                          # [nt,kt,256]
    out = torch.empty((nt, kt, words, 4), dtype=torch.uint8)
    for i in range(4):
        out[..., i] = (b + ((c >> (4 * i)) & 0xF)).to(torch.uint8)
    return out.contiguous().view(torch.int32).reshape(nt, kt, words)


def plane_bytes(grid: torch.Tensor) -> dict:
    """Exact resident byte accounting for one plane, stock vs coded."""
    e, n, kb = _check(grid)
    nt, kt = n // TILE_ROWS, kb // 4
    stock = e * nt * kt * WORDS_PER_TILE * 4
    coded = e * nt * kt * WORDS_PER_TILE * 2 + e * n
    return {"elements": e * n * kb, "stock_bytes": stock, "coded_bytes": coded,
            "ratio": coded / stock, "saved_bytes": stock - coded}
