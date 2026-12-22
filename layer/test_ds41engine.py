"""Desk test for the DS41_COPY_SLICE guard (no GPU, no torch)."""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ds41engine


class Fake:
    def __init__(self, n):
        self.shape = (n,)
    def __getitem__(self, sl):
        start = 0 if sl.start is None else sl.start
        assert start == 0 and sl.stop <= self.shape[0], (self.shape, sl)
        return Fake(sl.stop)
    def __repr__(self):
        return f"Fake({self.shape[0]})"


def main():
    calls = []
    fake_tc = types.SimpleNamespace()

    def original(idx_mapping, total_len, sources, num_sampled, verified, cut,
                 int_state, float_state, chosen, estimates, alloc, min_match,
                 lookahead, block, initial, indexed_upto=None):
        calls.append((num_sampled.shape[0],
                      None if verified is None else verified.shape[0],
                      None if cut is None else cut.shape[0],
                      idx_mapping.shape[0], indexed_upto))

    fake_tc.copy_alloc = original
    pkg = types.ModuleType("spark_ds41")
    samp = types.ModuleType("spark_ds41.sampling")
    samp.tilelang_copy = fake_tc
    sys.modules["spark_ds41"] = pkg
    sys.modules["spark_ds41.sampling"] = samp

    os.environ["DS41_COPY_SLICE"] = "1"
    ds41engine.install()
    assert getattr(fake_tc.copy_alloc, "_ds41_sliced", False), "guard not installed"

    # Observed: idx_mapping 58, num_sampled/verified/cut 60.
    fake_tc.copy_alloc(Fake(58), Fake(64), Fake(58), Fake(60), Fake(60), Fake(60),
                       None, None, Fake(58), Fake(58), Fake(58), 4, 5, 1, 0,
                       indexed_upto="iu")
    assert calls[-1] == (58, 58, 58, 58, "iu"), calls[-1]

    # Matching shapes are not copied/sliced; optional entries may be None.
    fake_tc.copy_alloc(Fake(64), Fake(64), Fake(64), Fake(64), Fake(64), Fake(64),
                       None, None, Fake(64), Fake(64), Fake(64), 4, 5, 1, 0)
    assert calls[-1] == (64, 64, 64, 64, None), calls[-1]
    fake_tc.copy_alloc(Fake(8), Fake(8), Fake(8), Fake(8), None, None,
                       None, None, Fake(8), Fake(8), Fake(8), 4, 5, 1, 0)
    assert calls[-1] == (8, None, None, 8, None), calls[-1]

    # Reinstall is idempotent.
    first = fake_tc.copy_alloc
    ds41engine.install()
    assert fake_tc.copy_alloc is first
    print("PASS: DS41_COPY_SLICE guard slices num_sampled/verified/cut to idx_mapping rows; "
          "idempotent; fail-open install path exercised")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
