"""w3_runtime.py — the DS41 W3 runtime installer (sitecustomize-called).

One monkeypatch, inert unless DS41_W3=1:

**Loader** — `_e8m0_scale_to_w4a8_sfb_inplace` is replaced: it builds the
coded plane (`coded_plane.build`) and returns it instead of the stock swizzled
plane. The stock plane is never materialised — that IS the memory prize (GB10
keeps freed memory charged, so a post-load repack saves nothing). The prepared
dict carries the returned uint8 buffer in the same `w13_sfb`/`w2_sfb` slots;
downstream dtype sniffs (trellis fp16) are unaffected.

The kernel bodies themselves (dynamic.py, tiny_decode.py) are SOURCE overlays
copied into site-packages by the launcher before boot; they read the flag from
the module env at import and need no ctor kwargs.
"""

from __future__ import annotations

import os
import sys

import torch

_INSTALLED = False


def _w3_enabled() -> bool:
    return os.environ.get("DS41_W3", "") == "1"


def install() -> bool:
    global _INSTALLED
    if _INSTALLED or not _w3_enabled():
        return _INSTALLED
    from b12x.moe.fused_moe import _impl as _impl_mod

    # the loader ---------------------------------------------------------
    stock_swizzle = _impl_mod._e8m0_scale_to_w4a8_sfb_inplace
    _impl_mod._ds41_stock_swizzle = stock_swizzle

    def _coded_swizzle(scale, *, weight_E, rows, k_dim, row_rotation=0,
                       gated_half_rows=None, **_):
        # ONLY the two MoE geometries are coded. Other callers (the mxfp4
        # quant method's own w4a8 setup passes different scale tensors,
        # [E, nt, kt] int32 at 1/256th the grid size) must get the stock
        # swizzle: coding them corrupts their sfb.
        if (rows, k_dim) not in ((1536, 5120), (5120, 768)):
            return stock_swizzle(
                scale,
                weight_E=weight_E,
                rows=rows,
                k_dim=k_dim,
                row_rotation=row_rotation,
                gated_half_rows=gated_half_rows,
            )
        _root = os.path.dirname(os.path.abspath(__file__))
        if _root not in sys.path:
            sys.path.insert(0, _root)
        from ds41spec.coded_plane import build as _build
        plane = _build(
            scale,
            weight_E=weight_E,
            rows=rows,
            k_dim=k_dim,
            row_rotation=row_rotation,
            gated_half_rows=gated_half_rows,
        )
        # Load-order rule: the stock swizzle converts the E8M0 grid IN PLACE
        # (its name says so; the no-tail path writes into the input's own
        # storage) — calling it before the coded build packs ALREADY-SWIZZLED
        # bytes. Build the coded plane from the pristine grid and never run the
        # stock swizzle under the flag.
        stock_bytes = rows * (k_dim // 32) * weight_E
        # load-time self-verification: decode the built plane and compare against
        # the stock swizzle of a PROTECTED copy of the grid
        grid_copy = scale.clone()
        stock_ref = stock_swizzle(
            grid_copy,
            weight_E=weight_E,
            rows=rows,
            k_dim=k_dim,
            row_rotation=row_rotation,
            gated_half_rows=gated_half_rows,
        )
        from ds41spec.coded_sfb import decode_tile as _decode_tile
        nt = rows // 256
        kt = k_dim // 128
        back = torch.empty(
            (weight_E, nt, kt, 1024), dtype=torch.uint8, device=scale.device
        )
        cb = plane.codes_bytes  # per-expert codes extent, bytes
        for e in range(weight_E):
            codes_e = (
                plane.bytes[e, :cb].view(torch.uint16).reshape(nt, kt, 256)
            )
            bases_e = plane.bytes[e, cb:]
            back[e] = _decode_tile(codes_e, bases_e).view(
                torch.uint8
            ).reshape(nt, kt, 1024)
        stock_u8 = stock_ref.view(torch.uint8).reshape(weight_E, nt, kt, 1024)
        bad = (back != stock_u8).any(dim=(1, 2, 3)).nonzero().flatten()
        if bad.numel():
            e0 = int(bad[0])
            diff = (back[e0] != stock_u8[e0]).nonzero()[0].tolist()
            print(
                f"[ds41-w3] SELF-CHECK FAIL: {bad.numel()} experts mismatch; "
                f"expert {e0} first bad (nt,kt,word,byte)={diff}",
                flush=True,
            )
            raise RuntimeError(
                "ds41-w3: coded-plane self-check failed for "
                f"{bad.numel()} expert(s); refusing to load"
            )
        print(
            f"[ds41-w3] self-check PASS: decode(coded) == stock sfb for "
            f"all {weight_E} experts",
            flush=True,
        )
        print(
            f"[ds41-w3] coded plane rows={rows} k={k_dim}: "
            f"{plane.bytes.numel():,} B vs stock {stock_bytes:,} B "
            f"({plane.bytes.numel() / stock_bytes:.4f}x); "
            f"stride={plane.stride:,}",
            flush=True,
        )
        if rows == 1536:
            # the tile-0 (code, base) oracle the tiny probe must match:
            # codes [E,nt,kt,256] uint16 and bases [E,rows] uint8, both in
            # dst-row order, at [0, codes_bytes) and [codes_bytes, ..)
            codes_e0 = plane.bytes[0, : 512].view(torch.uint16)[:256].tolist()
            bases_e0 = plane.bytes[0, 122880: 122905].tolist()
            for r in (0, 8, 16, 24):
                c = codes_e0[r]
                b = bases_e0[r]
                print(f"[ds41-w3] oracle row={r} code=0x{c:04x} base={b} "
                      f"byte0={int(b) + (int(c) & 0xF)}", flush=True)
        return plane.bytes.contiguous()

    _impl_mod._e8m0_scale_to_w4a8_sfb_inplace = _coded_swizzle

    # The kernel flag is set inside the overlay files themselves: dynamic.py
    # and the phase kernels read the env at import; the coded geometry is
    # derived at trace time from the launch-built tensor shapes.

    _INSTALLED = True
    print("[ds41-w3] runtime installed (loader)", flush=True)
    return True
