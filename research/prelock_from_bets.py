"""
Derive the honest pre-lock table for the FULL window from bets.csv.gz
(research/fetch_bets.py) — same schema as research/prelock.csv, so
research/h4_value.py runs on it unchanged (it overwrites prelock.csv after
backing up the old small one).

Cutoff blocks: lock block is taken as the LAST block containing any bet for
the epoch... no — bets can stop early. We map lock_ts -> block via the anchor
table (±~1 block), then pre-lock pool at T-cs = bets in blocks <= lock_blk - c/0.45.
Validation = log totals reproduce the chain final pools to <0.02 BNB.

    python3 -m research.prelock_from_bets
"""
import csv
import gzip
import shutil

from research.common import ROOT, load_rounds, load_lock_ts
from research.fetch_bets import ts_to_block, ANCH, OUT as BETS

PRELOCK = ROOT / "research" / "prelock.csv"
CUTOFFS = [2.0, 3.0, 5.0]
BLOCK_S = 0.45


def main():
    anchors = []
    with open(ANCH) as f:
        for r in csv.DictReader(f):
            anchors.append((int(r["ts"]), int(r["block"])))
    anchors.sort()
    ts = load_lock_ts()
    rounds = {r["epoch"]: r for r in load_rounds()}

    by_epoch = {}
    seen = set()
    with gzip.open(BETS, "rt") as f:
        for r in csv.DictReader(f):
            key = (r["epoch"], r["block"], r["side"], r["amount"], r["sender"])
            if key in seen:        # chunk-resume can rewrite a partial chunk
                continue
            seen.add(key)
            by_epoch.setdefault(int(r["epoch"]), []).append(
                (int(r["block"]), r["side"], float(r["amount"])))

    if PRELOCK.exists():
        shutil.move(str(PRELOCK), str(PRELOCK) + ".small.bak")
    n_val = 0
    with open(PRELOCK, "w", newline="") as f:
        w = csv.writer(f)
        hdr = ["epoch", "lock_ts", "final_bull", "final_bear", "outcome", "validated"]
        for c in CUTOFFS:
            hdr += [f"pre_bull_{c}", f"pre_bear_{c}"]
        w.writerow(hdr)
        for ep in sorted(by_epoch):
            rd = rounds.get(ep)
            if not rd or ep not in ts or rd["total"] <= 0:
                continue
            evs = by_epoch[ep]
            rb = sum(a for _, s, a in evs if s == "UP")
            rr = sum(a for _, s, a in evs if s == "DOWN")
            validated = int(abs(rb - rd["bull"]) < 0.02 and
                            abs(rr - rd["bear"]) < 0.02)
            n_val += validated
            lock_blk = ts_to_block(anchors, ts[ep][0])
            row = [ep, ts[ep][0], rd["bull"], rd["bear"], rd["outcome"], validated]
            for c in CUTOFFS:
                cb = lock_blk - int(c / BLOCK_S)
                pb = sum(a for blk, s, a in evs if s == "UP" and blk <= cb)
                pr = sum(a for blk, s, a in evs if s == "DOWN" and blk <= cb)
                row += [pb, pr]
            w.writerow(row)
    print(f"prelock.csv rebuilt for {len(by_epoch)} epochs ({n_val} validated)")


if __name__ == "__main__":
    main()
