"""
Faster full-window bet-event fetch: range-based getLogs (one topic filter, no
per-epoch queries) over ~5k-block chunks on the deep blxrbdn archive node.
~2.6k requests for the whole 34-day window vs ~20k for per-epoch fetching.

Output: research/bets.csv.gz (epoch, block, side, amount, sender) — same schema
as fetch_bets.py. Chunks are resumable via research/bets_chunks.done.

    python3 -m research.fetch_bets2
"""
import csv
import gzip
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from research.common import ROOT, load_lock_ts, load_rounds
from research.fetch_bets import build_anchors, ts_to_block, ANCH

RPC = "https://bsc.rpc.blxrbdn.com"
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
BULL = "0x438122d8cff518d18388099a5181f0d17a12b4f1b55faedf6e4a6acee0060c12"
BEAR = "0x0d8c1fe3e67ab767116a81f122b83c2557a8c2564019cb7c4f83de1aeb1f1f0d"
OUT = ROOT / "research" / "bets.csv.gz"
DONE = ROOT / "research" / "bets_chunks.done"
CHUNK = 5000


def rpc(payload, tries=5):
    for a in range(tries):
        try:
            r = requests.post(RPC, json=payload, timeout=30).json()
            if isinstance(r, list):
                if all("result" in x for x in r):
                    return r
            elif "result" in r:
                return r
        except Exception:
            pass
        time.sleep(0.4 * (a + 1))
    return None


def fetch_chunk(args):
    b0, b1 = args
    # batch both topics in one HTTP round-trip
    payload = [{"jsonrpc": "2.0", "id": i, "method": "eth_getLogs",
                "params": [{"address": PRED, "fromBlock": hex(b0),
                            "toBlock": hex(b1), "topics": [t]}]}
               for i, t in enumerate((BULL, BEAR))]
    r = rpc(payload)
    if r is None:
        return b0, None
    rows = []
    for item in r:
        side = "UP" if item["id"] == 0 else "DOWN"
        for l in item["result"]:
            rows.append((int(l["topics"][2], 16), int(l["blockNumber"], 16),
                         side, int(l["data"], 16) / 1e18,
                         "0x" + l["topics"][1][-40:]))
    return b0, rows


def main(lo_ts=None, hi_ts=None):
    ts = load_lock_ts()
    rounds = load_rounds()
    if lo_ts is None:
        lo_ts = ts[rounds[0]["epoch"]][0] - 420
    if hi_ts is None:
        hi_ts = ts[rounds[-1]["epoch"]][0] + 60
    anchors = []
    if ANCH.exists():
        with open(ANCH) as f:
            for r in csv.DictReader(f):
                anchors.append((int(r["ts"]), int(r["block"])))
        anchors.sort()
    if not anchors or lo_ts < anchors[0][0] or hi_ts > anchors[-1][0]:
        anchors = build_anchors(min(lo_ts, anchors[0][0] if anchors else lo_ts),
                                max(hi_ts, anchors[-1][0] if anchors else hi_ts))
    b_lo = ts_to_block(anchors, lo_ts) - 2000
    b_hi = ts_to_block(anchors, hi_ts) + 2000
    chunks = [(b, min(b + CHUNK - 1, b_hi)) for b in range(b_lo, b_hi, CHUNK)]
    done = set()
    if DONE.exists():
        done = {int(x) for x in open(DONE).read().split()}
    todo = [c for c in chunks if c[0] not in done]
    print(f"window blocks {b_lo}–{b_hi} | {len(chunks)} chunks, "
          f"{len(todo)} to fetch")

    f = gzip.open(OUT, "at" if OUT.exists() else "wt")
    w = csv.writer(f)
    if f.tell() == 0:
        w.writerow(["epoch", "block", "side", "amount", "sender"])
    df = open(DONE, "a")
    n = fails = rows_total = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=10) as p:
        for b0, rows in p.map(fetch_chunk, todo):
            n += 1
            if rows is None:
                fails += 1
                continue
            for row in rows:
                w.writerow([row[0], row[1], row[2], f"{row[3]:.8f}", row[4]])
            rows_total += len(rows)
            df.write(f"{b0}\n")
            if n % 100 == 0:
                f.flush()
                df.flush()
                rate = n / (time.time() - t0)
                print(f"  {n}/{len(todo)} chunks ({rows_total} bets, "
                      f"{fails} fails) ~{(len(todo)-n)/rate/60:.0f} min left",
                      flush=True)
    f.close()
    df.close()
    print(f"done: {n} chunks, {rows_total} bet events, {fails} failed -> {OUT}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3:
        main(int(sys.argv[1]), int(sys.argv[2]))
    else:
        main()
