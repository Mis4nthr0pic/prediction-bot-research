"""
Fast historical-round fetcher for the backtest cache.

Uses RAW JSON-RPC BATCHED eth_call (hundreds of rounds(epoch) reads per HTTP
request) across several public BSC RPCs — ~100x faster than one call at a time.
Read-only, no private key. Resumable (skips epochs already cached).

Run from the project root:
    python3 -m backtests.fetch_rounds [N]      (default 10000)
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

import db

PREDICTION_V2 = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
SELECTOR = "8c65c81f"   # rounds(uint256)
RPCS = [
    "https://bsc-dataseed.binance.org/",
    "https://bsc.publicnode.com",
    "https://bsc-dataseed1.defibit.io/",
    "https://bsc-dataseed1.ninicoin.io/",
    "https://bsc-dataseed2.binance.org/",
    "https://bsc-dataseed3.binance.org/",
]
BATCH = 120          # eth_calls per HTTP request
MAX_INFLIGHT = 6     # concurrent HTTP batches


def _calldata(epoch):
    return "0x" + SELECTOR + f"{epoch:064x}"


def _word(hexstr, i):
    return int(hexstr[i * 64:(i + 1) * 64] or "0", 16)


def _signed(v):
    return v - (1 << 256) if v >= (1 << 255) else v


def _decode(epoch, result_hex):
    """Decode the rounds() return into a row, or None if unresolved/empty."""
    h = result_hex[2:] if result_hex.startswith("0x") else result_hex
    if len(h) < 14 * 64:
        return None
    lock = _signed(_word(h, 4)) / 1e8
    close = _signed(_word(h, 5)) / 1e8
    total = _word(h, 8) / 1e18
    bull = _word(h, 9) / 1e18
    bear = _word(h, 10) / 1e18
    oracle = _word(h, 13) != 0
    if not (oracle and lock > 0 and close > 0):
        return None
    outcome = "TIE" if close == lock else ("UP" if close > lock else "DOWN")
    return (epoch, lock, close, bull, bear, total, 1, outcome)


def _current_epoch():
    for rpc in RPCS:
        try:
            r = requests.post(rpc, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                "params": [{"to": PREDICTION_V2, "data": "0x76671808"}, "latest"]},
                timeout=12)
            return int(r.json()["result"], 16)
        except Exception:
            continue
    raise RuntimeError("no RPC returned currentEpoch")


def _fetch_batch(epochs, rpc_idx):
    """One batched JSON-RPC request; returns list of decoded rows."""
    payload = [{"jsonrpc": "2.0", "id": ep, "method": "eth_call",
                "params": [{"to": PREDICTION_V2, "data": _calldata(ep)}, "latest"]}
               for ep in epochs]
    last_err = None
    for k in range(len(RPCS)):
        rpc = RPCS[(rpc_idx + k) % len(RPCS)]
        try:
            resp = requests.post(rpc, json=payload, timeout=20)
            data = resp.json()
            if not isinstance(data, list):
                last_err = str(data)[:80]
                continue
            rows = []
            for item in data:
                res = item.get("result")
                if res:
                    row = _decode(item["id"], res)
                    if row:
                        rows.append(row)
            return rows
        except Exception as e:
            last_err = str(e)[:80]
            continue
    print(f"    batch failed ({epochs[0]}..{epochs[-1]}): {last_err}")
    return []


def main(n):
    current = _current_epoch()
    start = max(current - n, 1)
    print(f"currentEpoch={current}  range [{start}, {current})")

    conn = db.get_conn()
    existing = {r[0] for r in conn.execute(
        "SELECT epoch FROM rounds_cache WHERE outcome IN ('UP','DOWN','TIE')").fetchall()}
    conn.close()
    todo = [ep for ep in range(start, current) if ep not in existing]
    print(f"cached: {len(existing)} | to fetch: {len(todo)}")
    if not todo:
        print("nothing to fetch."); return

    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    rows, done, t0 = [], 0, time.time()
    with ThreadPoolExecutor(max_workers=MAX_INFLIGHT) as pool:
        futs = {pool.submit(_fetch_batch, b, i): b for i, b in enumerate(batches)}
        for fut in as_completed(futs):
            rows.extend(fut.result())
            done += 1
            if done % 5 == 0 or done == len(batches):
                el = time.time() - t0
                print(f"  batch {done}/{len(batches)}  ({len(rows)} resolved)  "
                      f"{len(rows)/max(el,1e-9):.0f} rows/s")

    print(f"inserting {len(rows)} rows...")
    conn = db.get_conn()
    conn.executemany(
        "INSERT INTO rounds_cache (epoch, lock_price, close_price, bull_amount, "
        "bear_amount, total_amount, oracle_called, outcome) VALUES (?,?,?,?,?,?,?,?)",
        rows)
    conn.commit()
    tot = conn.execute("SELECT COUNT(*) FROM rounds_cache WHERE outcome IN ('UP','DOWN')").fetchone()[0]
    rng = conn.execute("SELECT MIN(epoch), MAX(epoch) FROM rounds_cache").fetchone()
    conn.close()
    print(f"✅ {time.time()-t0:.0f}s — rounds_cache now {tot} UP/DOWN rounds "
          f"(epochs {rng[0]}–{rng[1]})")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10000)
