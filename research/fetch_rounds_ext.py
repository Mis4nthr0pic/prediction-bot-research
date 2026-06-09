"""
Extend round history BACKWARD beyond rounds_cache via rounds() eth_calls
(state reads work on any full node; the deep log node covers bets to Nov 2025).

Writes research/rounds_ext.csv: epoch, lock_ts, close_ts, lock, close,
bull, bear, total, outcome — for epochs [first_cached - n_back, first_cached).

    python3 -m research.fetch_rounds_ext [n_back]
"""
import csv
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from research.common import ROOT, load_rounds

OUT = ROOT / "research" / "rounds_ext.csv"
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
    for attempt in range(5):
        rpc = RPCS[(wi + attempt) % len(RPCS)]
        try:
            r = requests.post(rpc, json={"jsonrpc": "2.0", "id": 1,
                                         "method": "eth_call",
                                         "params": [{"to": PRED, "data": data},
                                                    "latest"]},
                              timeout=12).json()
            h = r.get("result", "")[2:]
            if len(h) >= 14 * 64:
                def w(i):
                    v = int(h[i * 64:(i + 1) * 64], 16)
                    return v - (1 << 256) if (i in (4, 5) and v >= (1 << 255)) else v
                oracle = int(h[13 * 64:14 * 64], 16) == 1
                lock, close = w(4) / 1e8, w(5) / 1e8
                if not (oracle and w(2) > 0 and lock > 0 and close > 0):
                    return ep, "SKIP"
                out = "UP" if close > lock else ("DOWN" if close < lock else "TIE")
                return ep, [ep, w(2), w(3), lock, close, w(9) / 1e18,
                            w(10) / 1e18, w(8) / 1e18, out]
        except Exception:
            pass
        time.sleep(0.1)
    return ep, None


def main(n_back):
    first = load_rounds()[0]["epoch"]
    done = set()
    if OUT.exists():
        with open(OUT) as f:
            done = {int(r["epoch"]) for r in csv.DictReader(f)}
    todo = [e for e in range(first - n_back, first) if e not in done]
    print(f"extending {n_back} epochs back from {first} ({len(todo)} to fetch)")
    new = not OUT.exists()
    f = open(OUT, "a", newline="")
    w = csv.writer(f)
    if new:
        w.writerow(["epoch", "lock_ts", "close_ts", "lock", "close",
                    "bull", "bear", "total", "outcome"])
    ok = fail = skip = 0
    with ThreadPoolExecutor(max_workers=12) as p:
        futs = {p.submit(fetch_one, e, i): e for i, e in enumerate(todo)}
        for fut in as_completed(futs):
            ep, row = fut.result()
            if row == "SKIP":
                skip += 1
            elif row:
                w.writerow(row)
                ok += 1
            else:
                fail += 1
            if (ok + fail + skip) % 2000 == 0:
                f.flush()
                print(f"  {ok+fail+skip}/{len(todo)} (ok {ok} skip {skip} fail {fail})",
                      flush=True)
    f.close()
    print(f"done: ok {ok}, skip {skip}, fail {fail} -> {OUT}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 21600)
