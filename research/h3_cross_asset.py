"""
H3 — cross-asset lead: does BTC (or BNB's own) minute-scale momentum, measured
STRICTLY BEFORE lock, tilt the 5-minute Chainlink BNB outcome?

Timing spec (no lookahead):
  • Bet point = lock(t) − 2s.
  • A 1m kline [12:03,12:04) "closes" at 12:04:00 — usable only if its closeTime
    ≤ lock_ts − 2. We take the last fully-closed bar B before that and compute
    momentum over the m bars ending at B. Worst-case staleness ~62s, typical ~32s.
  • Outcome settles on Chainlink lock→close; our features come from Binance —
    different venue, so no mechanical identity, just (possible) lead-lag.

Rules tested: sign-of-momentum follow/fade for BTCUSDT and BNBUSDT over
m ∈ {1,3,5,15,60} minutes, with optional magnitude threshold; plus the
BTC-leads-BNB divergence rule (BTC moved, BNB hasn't yet → bet convergence).

Run:  python3 -m research.h3_cross_asset      (fetches ~100k klines once, cached)
"""
import csv
import time
from pathlib import Path

import requests

from research.common import (load_rounds, load_lock_ts, eval_bets, mc_pvalue,
                             analytic_pvalue, bh_fdr, walk_forward, HEADER,
                             fmt_row, ROOT)

CACHE = ROOT / "research" / "klines_{sym}.csv"
BINANCE = "https://api.binance.com/api/v3/klines"
OPP = {"UP": "DOWN", "DOWN": "UP"}


def fetch_klines(sym, t0_ms, t1_ms):
    path = Path(str(CACHE).format(sym=sym))
    if path.exists():
        with open(path) as f:
            return {int(r["open_ms"]): float(r["close"]) for r in csv.DictReader(f)}
    out = {}
    cur = t0_ms
    while cur < t1_ms:
        r = requests.get(BINANCE, params={"symbol": sym, "interval": "1m",
                                          "startTime": cur, "endTime": t1_ms,
                                          "limit": 1000}, timeout=20).json()
        if not isinstance(r, list) or not r:
            break
        for k in r:
            out[int(k[0])] = float(k[4])
        cur = int(r[-1][0]) + 60_000
        time.sleep(0.15)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_ms", "close"])
        for ms in sorted(out):
            w.writerow([ms, out[ms]])
    print(f"  {sym}: {len(out)} 1m bars cached -> {path.name}")
    return out


def mom_feature(kl, lock_ts, minutes):
    """% move over `minutes` minutes ending at the last bar that CLOSED ≤
    lock-2s: close(B) vs close(B - minutes bars). Bar open_ms B closes at
    B+60s. Returns None if bars missing. (Audit fix: the old version spanned
    only minutes-1 bars and made mom1 identically zero.)"""
    last_open = ((lock_ts - 2 - 60) // 60) * 60 * 1000   # last fully closed bar
    a = kl.get(last_open - minutes * 60_000)
    b = kl.get(last_open)
    if a is None or b is None or a <= 0:
        return None
    return (b - a) / a * 100


def main():
    rounds = load_rounds()
    ts = load_lock_ts()
    rounds = [r for r in rounds if r["epoch"] in ts]
    if len(rounds) < 1000:
        print("⚠ need research/lock_ts.csv first (python3 -m research.fetch_lock_ts)")
        return
    t0 = ts[rounds[0]["epoch"]][0] - 7200
    t1 = ts[rounds[-1]["epoch"]][1] + 600
    print("=" * 100)
    print(f"  H3 CROSS-ASSET LEAD — {len(rounds)} rounds | fetching/loading klines...")
    btc = fetch_klines("BTCUSDT", t0 * 1000, t1 * 1000)
    bnb = fetch_klines("BNBUSDT", t0 * 1000, t1 * 1000)
    print("=" * 100)

    def rule(sym_kl, minutes, mode, thresh=0.0):
        def fn(rs, _L=None):
            bets = []
            for i, rd in enumerate(rs):
                f = mom_feature(sym_kl, ts[rd["epoch"]][0], minutes)
                if f is None or abs(f) < thresh:
                    continue
                side = "UP" if f > 0 else "DOWN"
                bets.append((i, side if mode == "follow" else OPP[side]))
            return bets
        return fn

    def divergence(minutes, thresh):
        """BTC moved ≥thresh% over m min but BNB moved <thresh/3 → bet BNB
        catches up in BTC's direction."""
        def fn(rs, _L=None):
            bets = []
            for i, rd in enumerate(rs):
                lts = ts[rd["epoch"]][0]
                fb = mom_feature(btc, lts, minutes)
                fn_ = mom_feature(bnb, lts, minutes)
                if fb is None or fn_ is None:
                    continue
                if abs(fb) >= thresh and abs(fn_) < thresh / 3:
                    bets.append((i, "UP" if fb > 0 else "DOWN"))
            return bets
        return fn

    battery = []
    for sym, kl in (("BTC", btc), ("BNB", bnb)):
        for m in (1, 3, 5, 15, 60):
            for mode in ("follow", "fade"):
                battery.append((f"{sym}_mom{m}m_{mode}", rule(kl, m, mode)))
        battery.append((f"{sym}_mom5m>0.1%_follow", rule(kl, 5, "follow", 0.1)))
        battery.append((f"{sym}_mom5m>0.1%_fade", rule(kl, 5, "fade", 0.1)))
    for m, th in ((5, 0.15), (15, 0.3)):
        battery.append((f"BTCleads_div{m}m@{th}", divergence(m, th)))

    print(HEADER)
    print("  " + "-" * 96)
    results = []
    for name, fn in battery:
        bets = fn(rounds)
        r = eval_bets(rounds, bets)
        if r["n"] < 30:
            continue
        p = analytic_pvalue(rounds, bets)
        _, oos = walk_forward(rounds, fn)
        results.append((name, r, p, oos))
    adj = bh_fdr([p for _, _, p, _ in results])
    out = sorted(zip(results, adj), key=lambda x: x[0][1]["roi"], reverse=True)
    for (nm, r, p, oos), a in out:
        flag = " <== CANDIDATE" if (a < 0.05 and r["roi"] > 0 and oos["roi"] > 0
                                    and r["n"] >= 150) else ""
        print(fmt_row(nm, r, p, a, oos) + flag)
    print("\n  Feature staleness: last closed 1m bar (32–92s before lock). A surviving"
          "\n  candidate must ALSO be re-tested at finer granularity before deploying.")
    print("=" * 100)


if __name__ == "__main__":
    main()
