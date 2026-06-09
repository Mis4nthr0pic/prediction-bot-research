"""
H5 — crack bot #1's selection signal over the FULL 34-day rounds_cache window.

Data: bot 0xc2fa…0491's bet transactions via the Etherscan-v2 (BscScan) API
(txlist gives input+value+timestamp without archive RPC). Joined to
rounds_cache + lock_ts.

Questions, in order of value:
  1. SCALE & TIMING — how many bets, at what T-minus distribution? (If it bets
     at T-1s, *copying* it is impossible at our T-2s floor; knowing this kills
     or saves the copy-trade idea.)
  2. SELECTION — among rounds it COULD have bet, what separates picked rounds,
     using only features WE could compute pre-lock (prior outcomes/momentum/vol,
     prior pool skew/size, time-of-day)? If its picks are explainable by such
     features, we can replicate without seeing its flow.
  3. SKILL LOCATION — among its picks, does any prior-round feature predict the
     WIN? (= the ~3-point selection signal we're hunting.)
  NOTE: its final-pool share is reported descriptively (it bets last, so the
  final share ≈ what it saw), but our OWN entry rules never use round-t pool.

Run:  python3 -m research.h5_bot1
"""
import csv
import math
import os
import statistics as st
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from research.common import (load_rounds, load_lock_ts, payout_mult, bh_fdr,
                             ROOT, FEE)

BOT = "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
API = "https://api.etherscan.io/v2/api"
CACHE = ROOT / "research" / "bot1_txs.csv"

# function selectors — computed, never guessed
from web3 import Web3
SEL_BULL = Web3.keccak(text="betBull(uint256)")[:4].hex()
SEL_BEAR = Web3.keccak(text="betBear(uint256)")[:4].hex()
SEL_BULL = SEL_BULL if SEL_BULL.startswith("0x") else "0x" + SEL_BULL
SEL_BEAR = SEL_BEAR if SEL_BEAR.startswith("0x") else "0x" + SEL_BEAR


def api_key():
    for line in open(ROOT / ".env"):
        if line.startswith("BSCSCAN_API_KEY"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def fetch_txs():
    """Bot #1's bets for EVERY epoch in our window via the contract's
    ledger(epoch, addr) mapping — plain eth_calls on current state (no archive
    node, no explorer API). No per-bet timestamp (timing comes from the
    separate 22h log study: median ~T-1s)."""
    if CACHE.exists():
        with open(CACHE) as f:
            return [dict(r) for r in csv.DictReader(f)]
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from backtests.investigate_bot import ledger_batch, BATCH
    epochs = [r["epoch"] for r in load_rounds()]
    out = []
    chunks = [epochs[i:i + BATCH] for i in range(0, len(epochs), BATCH)]
    found = {}
    with ThreadPoolExecutor(max_workers=8) as p:
        futs = {p.submit(ledger_batch, c, BOT, i): i for i, c in enumerate(chunks)}
        done = 0
        for f in as_completed(futs):
            found.update(f.result())
            done += 1
            if done % 20 == 0:
                print(f"  ledger scan {done}/{len(chunks)} chunks, "
                      f"{len(found)} bets", flush=True)
    for ep in sorted(found):
        b = found[ep]
        out.append({"epoch": str(ep),
                    "side": "UP" if b["position"] == 0 else "DOWN",
                    "amount": str(b["amount"]), "ts": "0", "block": "0", "ok": "0"})
    with open(CACHE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["epoch", "side", "amount", "ts", "block", "ok"])
        w.writeheader()
        w.writerows(out)
    return out


def ret(rd):
    return (rd["close"] - rd["lock"]) / rd["lock"] * 100 if rd["lock"] > 0 else 0.0


def binom_p(w, n, p0=0.5):
    if not n:
        return 1.0
    z = (w - n * p0 - 0.5) / math.sqrt(n * p0 * (1 - p0))
    return 0.5 * math.erfc(z / math.sqrt(2))


def main():
    rounds = load_rounds()
    ts = load_lock_ts()
    by_epoch = {r["epoch"]: (i, r) for i, r in enumerate(rounds)}
    print("=" * 96)
    txs = [t for t in fetch_txs() if t["ok"] == "0"]
    txs = [t for t in txs if int(t["epoch"]) in by_epoch]
    print(f"  H5 BOT#1 TEARDOWN — {len(txs)} bets inside our {len(rounds)}-round window")
    if len(txs) < 50:
        print("  ⚠ too few joined bets — check API key / selectors"); return

    # one bet per epoch (it may split; merge)
    bets = {}
    for t in txs:
        e = int(t["epoch"])
        b = bets.setdefault(e, {"epoch": e, "side": t["side"], "amount": 0.0,
                                "ts": int(t["ts"])})
        b["amount"] += float(t["amount"])
        b["ts"] = max(b["ts"], int(t["ts"]))
        b["side"] = t["side"]                      # last side (it doesn't flip-flop)
    bets = [bets[e] for e in sorted(bets)]
    print(f"  distinct epochs bet: {len(bets)} "
          f"({len(bets)/len(rounds)*100:.1f}% of rounds) | "
          f"median stake {st.median(b['amount'] for b in bets):.3f} BNB")

    # 1. timing (only when real tx timestamps exist; the ledger path has none)
    if ts and any(b["ts"] for b in bets):
        tt = [(ts[b['epoch']][0] - b["ts"]) for b in bets
              if b["epoch"] in ts and b["ts"] > 0]
        if tt:
            tt.sort()
            q = lambda x: tt[int(len(tt) * x)]
            print(f"\n  ── 1. TIMING (secs before lock) ──")
            print(f"  median T-{st.median(tt):.0f}s | p10 T-{q(.1):.0f}s | p90 T-{q(.9):.0f}s"
                  f" | ≤3s: {sum(1 for x in tt if x <= 3)/len(tt)*100:.0f}%"
                  f" | ≥10s: {sum(1 for x in tt if x >= 10)/len(tt)*100:.0f}%")
            print("  (copyable only if a useful share of its bets land ≥3s before lock)")

    # outcome & payout
    w = 0
    net = 0.0
    fin_sh = []
    for b in bets:
        i, rd = by_epoch[b["epoch"]]
        won = b["side"] == rd["outcome"]
        m = payout_mult(rd, b["side"])
        net += (m - 1) if won else -1.0
        w += won
        share = (rd["bull"] if b["side"] == "UP" else rd["bear"]) / rd["total"] \
            if rd["total"] > 0 else 0.5
        fin_sh.append(share)
        b.update(won=won, mult=m, fin_share=share, idx=i)
    n = len(bets)
    impl = st.mean(fin_sh)
    print(f"\n  ── headline ── win {w/n*100:.2f}% vs pool-implied {impl*100:.1f}% "
          f"(skill {((w/n)-impl)*100:+.1f} pts) | ROI/bet {net/n*100:+.2f}% | "
          f"net {net:+.1f}u | p(skill)={binom_p(w, n, impl):.4f}")

    # 2. SELECTION — picked vs unpicked rounds on OUR pre-lock-computable features
    print(f"\n  ── 2. SELECTION: picked vs unpicked rounds (features we could see) ──")
    picked = {b["epoch"] for b in bets}

    def feats(i):
        rs = rounds
        f = {}
        f["prior_vol12"] = st.mean(abs(ret(rs[i - 2 - j])) for j in range(12))
        f["prior_pool"] = rs[i - 1]["total"]
        f["prior_skew"] = abs((rs[i - 1]["bull"] / rs[i - 1]["total"]) - 0.5) \
            if rs[i - 1]["total"] > 0 else 0
        f["prior_absmove"] = abs(ret(rs[i - 1]))
        f["streak_len"] = next((k for k in range(1, 8)
                                if i - 1 - k < 0 or rs[i - 1 - k]["outcome"] != rs[i - 1]["outcome"]), 8)
        return f

    tsmap = load_lock_ts()
    pick_rows, skip_rows = [], []
    for i in range(20, len(rounds)):
        f = feats(i)
        if tsmap.get(rounds[i]["epoch"]):
            f["hour"] = datetime.fromtimestamp(tsmap[rounds[i]["epoch"]][0],
                                               tz=timezone.utc).hour
        (pick_rows if rounds[i]["epoch"] in picked else skip_rows).append(f)
    for k in ("prior_vol12", "prior_pool", "prior_skew", "prior_absmove", "streak_len"):
        a = [r[k] for r in pick_rows]
        bvals = [r[k] for r in skip_rows]
        print(f"  {k:<16} picked med {st.median(a):8.3f}  vs unpicked {st.median(bvals):8.3f}")
    if pick_rows and "hour" in pick_rows[0]:
        hrs = [r.get("hour") for r in pick_rows if r.get("hour") is not None]
        if hrs:
            hist = {h: hrs.count(h) for h in range(24)}
            top = sorted(hist, key=hist.get, reverse=True)[:5]
            print(f"  bet-hours (UTC) top5: {[(h, hist[h]) for h in top]} of {len(hrs)}")

    # 3. SKILL LOCATION — within its picks, what predicts the win?
    print(f"\n  ── 3. WIN PREDICTORS within its picks (the 3-pt signal hunt) ──")
    cells = []
    for k in ("prior_vol12", "prior_pool", "prior_skew", "prior_absmove"):
        vals = sorted(feats(b["idx"])[k] for b in bets if b["idx"] >= 20)
        med = vals[len(vals) // 2]
        for lab, cond in ((f"{k}<med", lambda v, m=med: v < m),
                          (f"{k}>=med", lambda v, m=med: v >= m)):
            g = [b for b in bets if b["idx"] >= 20 and cond(feats(b["idx"])[k])]
            if len(g) < 30:
                continue
            gw = sum(b["won"] for b in g)
            gimpl = st.mean(b["fin_share"] for b in g)
            groi = sum((b["mult"] - 1) if b["won"] else -1 for b in g) / len(g)
            cells.append((lab, len(g), gw / len(g) * 100, gimpl * 100,
                          (gw / len(g) - gimpl) * 100, groi * 100,
                          binom_p(gw, len(g), gimpl)))
    # streak side context: does it fade or follow streaks?
    adj = bh_fdr([c[6] for c in cells])
    print(f"  {'cell':<22}{'n':>5}{'win%':>7}{'impl%':>7}{'skill':>7}{'ROI':>8}{'p':>8}{'p.adj':>8}")
    for (lab, gn, gwp, gim, sk, groi, p), a in zip(cells, adj):
        mark = "  <==" if a < 0.05 else ""
        print(f"  {lab:<22}{gn:>5}{gwp:>6.1f}%{gim:>6.1f}%{sk:>+6.1f}{groi:>+7.1f}%"
              f"{p:>8.3f}{a:>8.3f}{mark}")

    print("\n  NOTE: fin_share is what bot1 saw (it bets last) — descriptive of ITS")
    print("  behavior. Any rule WE deploy must come from section-2/3 features only.")
    print("=" * 96)


if __name__ == "__main__":
    main()
