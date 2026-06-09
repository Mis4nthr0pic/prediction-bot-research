"""
Fetch the exact lock TIMESTAMP for every epoch in rounds_cache (needed to join
rounds to wall-clock time / Binance klines). Round cadence targets 300s but
keeper delays drift, so we fetch real lockTimestamp per epoch from contract
state (cheap eth_call, works on non-archive nodes — round structs live in
current state).

Resumable: appends to research/lock_ts.csv, skips epochs already present.

Run:  python3 -m research.fetch_lock_ts
"""
import csv
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

from research.common import load_rounds, ROOT

OUT = ROOT / "research" / "lock_ts.csv"
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
SEL_ROUNDS = "8c65c81f"
RPCS = [
    "https://bsc-dataseed1.defibit.io",
    "https://bsc-dataseed1.ninicoin.io",
    "https://bsc-dataseed.bnbchain.org",
    "https://bsc-dataseed2.bnbchain.org",
    "https://bsc.publicnode.com",
    "https://bsc-rpc.publicnode.com",
]


def fetch_one(ep, wi):
    data = "0x" + SEL_ROUNDS + f"{ep:064x}"
    for attempt in range(4):
        rpc = RPCS[(wi + attempt) % len(RPCS)]
        try:
            r = requests.post(rpc, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                         "params": [{"to": PRED, "data": data}, "latest"]},
                              timeout=12).json()
            h = r.get("result", "")[2:]
            if len(h) >= 14 * 64:
                w = lambda i: int(h[i * 64:(i + 1) * 64], 16)
                lock_ts, close_ts = w(2), w(3)
                bull, bear, total = w(9) / 1e18, w(10) / 1e18, w(8) / 1e18
                if lock_ts > 0:
                    return ep, lock_ts, close_ts, bull, bear, total
        except Exception:
            pass
        time.sleep(0.15)
    return ep, None, None, None, None, None


def main():
    epochs = [r["epoch"] for r in load_rounds()]
    done = set()
    if OUT.exists():
        with open(OUT) as f:
            done = {int(row["epoch"]) for row in csv.DictReader(f)}
    todo = [e for e in epochs if e not in done]
    print(f"{len(epochs)} epochs total, {len(done)} cached, fetching {len(todo)}...")
    if not todo:
        return
    new = OUT.exists() is False
    f = open(OUT, "a", newline="")
    w = csv.writer(f)
    if new:
        w.writerow(["epoch", "lock_ts", "close_ts", "bull", "bear", "total"])
    ok = fail = 0
    with ThreadPoolExecutor(max_workers=12) as p:
        futs = {p.submit(fetch_one, e, i): e for i, e in enumerate(todo)}
        for fut in as_completed(futs):
            ep, lts, cts, bull, bear, total = fut.result()
            if lts:
                w.writerow([ep, lts, cts, bull, bear, total])
                ok += 1
            else:
                fail += 1
            if (ok + fail) % 500 == 0:
                f.flush()
                print(f"  {ok+fail}/{len(todo)}  (ok {ok}, fail {fail})", flush=True)
    f.close()
    print(f"done: ok {ok}, fail {fail} -> {OUT}")


if __name__ == "__main__":
    main()
