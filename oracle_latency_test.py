"""
Does the oracle-latency edge still work TODAY?

The PancakePrediction lockPrice comes from the Chainlink BNB/USD feed, which
lags real spot. If real Binance spot at lock-time has already moved past the
(stale) Chainlink lockPrice, the round should be more likely to settle that way.
This measures whether sign(binance_spot_at_lock - chainlink_lockPrice) predicts
sign(closePrice - lockPrice) on recent rounds — i.e. whether bot #2's edge is
alive or dead.

    python3 -m backtests.oracle_latency_test [n_rounds]    (default 1500)
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
SEL_ROUNDS = "8c65c81f"
SEL_CUR = "76671808"
RPCS = ["https://bsc.publicnode.com", "https://bsc-dataseed1.defibit.io/",
        "https://bsc-dataseed1.ninicoin.io/", "https://bsc-dataseed.binance.org/"]
BATCH = 100
FEE = 0.97


def _w(h, i):
    return int(h[i * 64:(i + 1) * 64] or "0", 16)


def _signed(v):
    return v - (1 << 256) if v >= (1 << 255) else v


def _post(payload, idx):
    for k in range(len(RPCS)):
        try:
            d = requests.post(RPCS[(idx + k) % len(RPCS)], json=payload, timeout=20).json()
            if isinstance(d, list):
                return d
        except Exception:
            continue
    return []


def _current_epoch():
    d = _post([{"jsonrpc": "2.0", "id": 1, "method": "eth_call",
               "params": [{"to": PRED, "data": "0x" + SEL_CUR}, "latest"]}], 0)
    return int(d[0]["result"], 16) if d else None


def rounds_batch(epochs, idx):
    payload = [{"jsonrpc": "2.0", "id": ep, "method": "eth_call", "params": [
        {"to": PRED, "data": "0x" + SEL_ROUNDS + f"{ep:064x}"}, "latest"]} for ep in epochs]
    out = {}
    for item in _post(payload, idx):
        h = (item.get("result") or "")[2:]
        if len(h) >= 14 * 64:
            lock_p, close_p = _signed(_w(h, 4)) / 1e8, _signed(_w(h, 5)) / 1e8
            if _w(h, 13) and lock_p > 0 and close_p > 0:   # oracleCalled + resolved
                out[item["id"]] = {"lock_ts": _w(h, 2), "lock_price": lock_p,
                                   "close_price": close_p,
                                   "bull": _w(h, 9) / 1e18, "bear": _w(h, 10) / 1e18,
                                   "total": _w(h, 8) / 1e18}
    return out


def binance_spot_before(lock_ts, offset=5):
    """Binance BNBUSDT spot at (lock_ts - offset) seconds — STRICTLY before lock,
    using 1-second klines (no lookahead). Returns the last close <= lock_ts-offset."""
    end = (lock_ts - offset) * 1000
    start = end - 15_000
    url = ("https://api.binance.com/api/v3/klines?symbol=BNBUSDT&interval=1s"
           f"&startTime={start}&endTime={end}&limit=20")
    try:
        data = requests.get(url, timeout=12).json()
        if isinstance(data, list) and data:
            return float(data[-1][4])     # close of the last 1s candle <= lock-offset
    except Exception:
        pass
    return None


def main(n):
    cur = _current_epoch()
    if not cur:
        print("RPC failed"); return
    epochs = list(range(cur - n, cur))
    print(f"Fetching {n} recent rounds (epochs {epochs[0]}–{epochs[-1]})...")
    rounds = {}
    for _pass in range(4):                      # retry missing (RPC batches drop)
        missing = [e for e in epochs if e not in rounds]
        if not missing:
            break
        batches = [missing[i:i + BATCH] for i in range(0, len(missing), BATCH)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(rounds_batch, b, i): i for i, b in enumerate(batches)}
            for f in as_completed(futs):
                rounds.update(f.result())
    items = [dict(epoch=e, **rounds[e]) for e in sorted(rounds) if rounds[e]["lock_ts"]]
    print(f"  resolved rounds with data: {len(items)}")
    if len(items) < 100:
        print(f"only {len(items)} resolved rounds — try a larger n"); return

    # Limit to keep Binance happy (1 request per round). Newest first.
    items = items[-min(len(items), 2000):]
    print(f"Fetching Binance 1s spot at lock-5s for {len(items)} rounds (no lookahead)...")
    spots = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(binance_spot_before, r["lock_ts"], 5): r["epoch"] for r in items}
        for f in as_completed(futs):
            v = f.result()
            if v:
                spots[futs[f]] = v

    tested = 0
    res = {"latency": [0, 0], "latency_0.05": [0, 0], "latency_0.10": [0, 0]}
    pnl = {"latency": 0.0, "latency_0.05": 0.0, "latency_0.10": 0.0}
    for r in items:
        spot = spots.get(r["epoch"])
        if not spot or spot <= 0:
            continue
        lp, cp = r["lock_price"], r["close_price"]
        outcome = "UP" if cp > lp else ("DOWN" if cp < lp else "TIE")
        if outcome == "TIE":
            continue
        tested += 1
        diff_pct = (spot - lp) / lp * 100      # spot's dislocation from the stale oracle
        sig = "UP" if spot > lp else "DOWN"
        win_pool = r["bull"] if sig == "UP" else r["bear"]
        mult = (r["total"] * FEE / win_pool) if win_pool > 0 else 1.94
        gain = (mult - 1) if sig == outcome else -1
        res["latency"][0] += (sig == outcome); res["latency"][1] += 1
        pnl["latency"] += gain
        for thr, key in [(0.05, "latency_0.05"), (0.10, "latency_0.10")]:
            if abs(diff_pct) >= thr:
                res[key][0] += (sig == outcome); res[key][1] += 1
                pnl[key] += gain

    print("\n" + "=" * 66)
    print(f"  ORACLE-LATENCY TEST (NO LOOKAHEAD — spot at lock−5s) — {tested} rounds")
    print("=" * 66)
    import math
    def pval(w, t):  # one-sided P(>=w wins | p=0.5), normal approx
        if t == 0:
            return 1.0
        z = (w - 0.5 * t) / math.sqrt(0.25 * t)
        return 0.5 * math.erfc(z / math.sqrt(2))
    print(f"  {'Signal':<28}{'Bets':>6}{'Win%':>8}{'ROI/bet':>9}{'p(skill)':>10}{'  verdict'}")
    print("  " + "-" * 70)
    for name, label in [("latency", "spot vs oracle lock"),
                        ("latency_0.05", "  + |dislocation|≥0.05%"),
                        ("latency_0.10", "  + |dislocation|≥0.10%")]:
        w, t = res[name]
        if not t:
            continue
        wr = w / t * 100
        roi = pnl[name] / t * 100
        p = pval(w, t)
        sig = "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.1 else ""
        verdict = "EDGE" if (wr > 51.5 and p < 0.05) else ("promising" if wr > 51.5 else "DEAD")
        print(f"  {label:<28}{t:>6}{wr:>7.2f}%{roi:>8.2f}%{p:>9.3f}{sig:<3} {verdict}")
    print("\n  Break-even ≈ 51.5% (3% rake). p(skill) = chance the win rate beats")
    print("  a coin flip by luck (need < 0.05 to trust it). ~50% = dead.")
    print("  Spot is read STRICTLY before lock (no lookahead) and is actionable")
    print("  (you'd bet ~5s out). lockPrice≈the stale oracle value at bet time.")
    print("=" * 66)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1500)
