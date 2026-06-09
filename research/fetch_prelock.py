"""
Reconstruct pre-lock pools from BetBull/BetBear event logs and PERSIST them
(reconstruct_prelock.py only prints). Each row carries a `validated` flag:
the event-log sum reproduces the chain's final pool to <0.02 BNB — rows that
fail it have incomplete logs and MUST be excluded from value analysis.

Writes research/prelock.csv: one row per round with pre-lock pools at several
cutoffs plus final pools and outcome.

    python3 -m research.fetch_prelock [n_rounds] [rpc_url]
"""
import csv
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from research.common import ROOT

sys.path.insert(0, str(ROOT))
from backtests.reconstruct_prelock import (_pool, _contract, fetch_round,
                                           fetch_logs)

OUT = ROOT / "research" / "prelock.csv"
CUTOFFS = [2.0, 3.0, 5.0]


def main(n):
    nowblk = _pool[0].eth.block_number
    t_now = _pool[0].eth.get_block(nowblk)["timestamp"]
    t_old = _pool[0].eth.get_block(nowblk - 8000)["timestamp"]
    bt = (t_now - t_old) / 8000.0
    cur = _contract.functions.currentEpoch().call()
    print(f"block time {bt:.3f}s | currentEpoch {cur} | fetching {n} rounds")

    done_eps = set()
    if OUT.exists():
        with open(OUT) as f:
            done_eps = {int(r["epoch"]) for r in csv.DictReader(f)}

    epochs = [e for e in range(cur - n - 2, cur - 2) if e not in done_eps]
    rounds = {}
    with ThreadPoolExecutor(max_workers=10) as p:
        futs = {p.submit(fetch_round, e, i): e for i, e in enumerate(epochs)}
        for f in as_completed(futs):
            r = f.result()
            if r and r["outcome"] != "TIE":
                rounds[r["epoch"]] = r
    items = [rounds[e] for e in sorted(rounds)]
    print(f"  resolved: {len(items)} new rounds — fetching logs...")

    span = int(330 / bt)
    new_file = not OUT.exists()
    f = open(OUT, "a", newline="")
    w = csv.writer(f)
    if new_file:
        hdr = ["epoch", "lock_ts", "final_bull", "final_bear", "outcome", "validated"]
        for c in CUTOFFS:
            hdr += [f"pre_bull_{c}", f"pre_bear_{c}"]
        w.writerow(hdr)

    n_ok = n_val = 0
    lock = __import__("threading").Lock()

    def work(args):
        i, r = args
        lock_block = nowblk - int((t_now - r["lock_ts"]) / bt)
        evs = fetch_logs(r, lock_block, span, i)
        if evs is None:
            return None
        rb = sum(a for _, s, a in evs if s == "UP")
        rr = sum(a for _, s, a in evs if s == "DOWN")
        validated = int(abs(rb - r["final_bull"]) < 0.02 and
                        abs(rr - r["final_bear"]) < 0.02)
        row = [r["epoch"], r["lock_ts"], r["final_bull"], r["final_bear"],
               r["outcome"], validated]
        for c in CUTOFFS:
            cb = lock_block - int(c / bt)
            pb = sum(a for blk, s, a in evs if s == "UP" and blk <= cb)
            pr = sum(a for blk, s, a in evs if s == "DOWN" and blk <= cb)
            row += [pb, pr]
        return row, validated

    done = 0
    with ThreadPoolExecutor(max_workers=5) as p:
        for res in p.map(work, enumerate(items)):
            done += 1
            if res:
                row, validated = res
                with lock:
                    w.writerow(row)
                n_ok += 1
                n_val += validated
            if done % 100 == 0:
                f.flush()
                print(f"  {done}/{len(items)} ({n_ok} ok, {n_val} validated)",
                      flush=True)
    f.close()
    print(f"done: {n_ok} rows ({n_val} validated) -> {OUT}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 900)
