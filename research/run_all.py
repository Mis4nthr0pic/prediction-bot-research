"""
Driver: run the entire research battery in order, teeing output to
research/out/<step>.log so results survive the session.

    python3 -m research.run_all            # everything
    python3 -m research.run_all h1 h4      # subset
"""
import contextlib
import io
import sys
import time
import traceback
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)

STEPS = ["inventory", "h1_sweep", "fetch_lock_ts", "h2_regimes",
         "h3_cross_asset", "h4_prelock", "h5_bot1"]


def run(step):
    import runpy
    print(f"\n{'#'*100}\n# {step}\n{'#'*100}", flush=True)
    buf = io.StringIO()

    class Tee:
        def write(self, s):
            sys.__stdout__.write(s)
            buf.write(s)
        def flush(self):
            sys.__stdout__.flush()

    t0 = time.time()
    old = sys.stdout
    sys.stdout = Tee()
    try:
        runpy.run_module(f"research.{step}", run_name="__main__")
        status = "OK"
    except Exception:
        traceback.print_exc(file=sys.stdout)
        status = "FAIL"
    finally:
        sys.stdout = old
    (OUT / f"{step}.log").write_text(buf.getvalue())
    print(f"# {step}: {status} in {time.time()-t0:.0f}s -> research/out/{step}.log",
          flush=True)


if __name__ == "__main__":
    steps = sys.argv[1:] or STEPS
    for s in steps:
        run(s if s in STEPS else next(x for x in STEPS if x.startswith(s)))
