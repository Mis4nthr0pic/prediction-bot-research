"""
Full-window bet-event fetch (the big one): every BetBull/BetBear event for all
~9.8k cached rounds via the deep blxrbdn archive node (probed: logs back to
2025-11, covering our whole 34-day window).

Output research/bets.csv.gz: epoch, block, side, amount_bnb, sender
Plus research/block_anchors.csv: block->timestamp anchors for time mapping.

One pass powers: honest pre-lock pools at any cutoff (H4 at n~9k), bot #1
entry/timing teardown (H5), and per-wallet sharp-flow discovery (H6).

Lock-block estimation: piecewise-linear interpolation between ~60 exact
timestamp anchors (block time drifts; a single global rate would miss rounds
by thousands of blocks over 34 days). Validation per round = log sums match
the chain's final pools.

    python3 -m research.fetch_bets
"""
import csv
import gzip
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from research.common import ROOT, load_rounds, load_lock_ts

RPC = "https://bsc.rpc.blxrbdn.com"
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
BULL = "0x438122d8cff518d18388099a5181f0d17a12b4f1b55faedf6e4a6acee0060c12"
BEAR = "0x0d8c1fe3e67ab767116a81f122b83c2557a8c2564019cb7c4f83de1aeb1f1f0d"
OUT = ROOT / "research" / "bets.csv.gz"
ANCH = ROOT / "research" / "block_anchors.csv"


def rpc(method, params, tries=4):
    for a in range(tries):
        try:
            r = requests.post(RPC, json={"jsonrpc": "2.0", "id": 1,
                                         "method": method, "params": params},
                              timeout=25).json()
            if "result" in r and r["result"] is not None:
                return r["result"]
        except Exception:
            pass
        time.sleep(0.3 * (a + 1))
    return None


def block_ts(b):
    r = rpc("eth_getBlockByNumber", [hex(b), False])
    return int(r["timestamp"], 16) if r else None


def build_anchors(lo_ts, hi_ts):
    """~60 (block, ts) anchors spanning [lo_ts, hi_ts] via coarse binary search."""
    head = int(rpc("eth_blockNumber", []), 16)
    head_ts = block_ts(head)
    # find a block older than lo_ts by stepping back with a rough rate
    rate = 0.45
    lo_blk = head - int((head_ts - lo_ts) / rate) - 40000
    while True:
        ts = block_ts(lo_blk)
        if ts is None:
            lo_blk += 20000
            continue
        if ts < lo_ts - 3600:
            break
        lo_blk -= int((ts - (lo_ts - 7200)) / rate)
    anchors = []
    n_anchor = 60
    for k in range(n_anchor + 1):
        b = lo_blk + (head - lo_blk) * k // n_anchor
        ts = block_ts(b)
        if ts:
            anchors.append((ts, b))
    anchors.sort()
    with open(ANCH, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts", "block"])
        w.writerows(anchors)
    return anchors


def ts_to_block(anchors, ts):
    """Piecewise-linear ts -> block."""
    import bisect
    i = bisect.bisect_left(anchors, (ts, 0))
    if i <= 0:
        a, b = anchors[0], anchors[1]
    elif i >= len(anchors):
        a, b = anchors[-2], anchors[-1]
    else:
        a, b = anchors[i - 1], anchors[i]
    if b[0] == a[0]:
        return a[1]
    return int(a[1] + (b[1] - a[1]) * (ts - a[0]) / (b[0] - a[0]))


def fetch_epoch(args):
    ep, lock_blk, span = args
    ep_topic = "0x" + f"{ep:064x}"
    out = []
    for topic, side in ((BULL, "UP"), (BEAR, "DOWN")):
        logs = rpc("eth_getLogs", [{"address": PRED,
                                    "fromBlock": hex(lock_blk - span),
                                    "toBlock": hex(lock_blk + 20),
                                    "topics": [topic, None, ep_topic]}])
        if logs is None:
            return ep, None
        for l in logs:
            out.append((int(l["blockNumber"], 16), side,
                        int(l["data"], 16) / 1e18,
                        "0x" + l["topics"][1][-40:]))
    return ep, out


def main():
    rounds = load_rounds()
    ts = load_lock_ts()
    rounds = [r for r in rounds if r["epoch"] in ts]
    lo_ts = ts[rounds[0]["epoch"]][0] - 600
    hi_ts = ts[rounds[-1]["epoch"]][0] + 600
    done = set()
    if OUT.exists():
        with gzip.open(OUT, "rt") as f:
            done = {int(r["epoch"]) for r in csv.DictReader(f)}
        print(f"resuming: {len(done)} epochs already fetched")

    print("building block-time anchors...")
    anchors = build_anchors(lo_ts, hi_ts)
    print(f"  {len(anchors)} anchors, span {anchors[0][1]}–{anchors[-1][1]}")

    todo = []
    for r in rounds:
        if r["epoch"] in done:
            continue
        lts = ts[r["epoch"]][0]
        lb = ts_to_block(anchors, lts)
        todo.append((r["epoch"], lb, int(340 / 0.45)))
    print(f"fetching logs for {len(todo)} epochs (2 getLogs each)...")

    mode = "at" if OUT.exists() else "wt"
    f = gzip.open(OUT, mode)
    w = csv.writer(f)
    if mode == "wt":
        w.writerow(["epoch", "block", "side", "amount", "sender"])
    n_ok = n_fail = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as p:
        for ep, evs in p.map(fetch_epoch, todo):
            if evs is None:
                n_fail += 1
                continue
            for blk, side, amt, snd in evs:
                w.writerow([ep, blk, side, f"{amt:.8f}", snd])
            n_ok += 1
            if n_ok % 250 == 0:
                f.flush()
                rate = n_ok / (time.time() - t0)
                eta = (len(todo) - n_ok - n_fail) / rate / 60
                print(f"  {n_ok+n_fail}/{len(todo)} (fail {n_fail}) "
                      f"~{eta:.0f} min left", flush=True)
    f.close()
    print(f"done: {n_ok} epochs ok, {n_fail} failed -> {OUT}")


if __name__ == "__main__":
    main()
