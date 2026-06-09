"""
Reconstruct HISTORICAL pre-lock pools from bet event logs — and backtest bot #1's
value rule honestly on real past rounds (no waiting for the live collector).

The chain only stores the FINAL pool, but every bet emits a BetBull/BetBear event
with its amount + block. Summing bets up to (lock − cutoff) reconstructs the pool
exactly as it looked at the moment you'd bet. We then test: decide the underdog on
the PRE-LOCK pool, get paid at FINAL odds, win on the actual outcome.

    python3 -m backtests.reconstruct_prelock [n_rounds] [cutoff_secs ...]
    e.g.  python3 -m backtests.reconstruct_prelock 1000 2 3 5
"""
import sys
import statistics as st
from concurrent.futures import ThreadPoolExecutor, as_completed

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
BULL = "0x438122d8cff518d18388099a5181f0d17a12b4f1b55faedf6e4a6acee0060c12"
BEAR = "0x0d8c1fe3e67ab767116a81f122b83c2557a8c2564019cb7c4f83de1aeb1f1f0d"
# getLogs-capable ARCHIVE nodes (probed): blxrbdn ~25h+, publicnode ~6-12h.
# Free Chainstack/dataseed are NON-archive (logs only ~last minute) so excluded.
LOG_RPCS = ["https://bsc.rpc.blxrbdn.com", "https://bsc.publicnode.com",
            "https://bsc-rpc.publicnode.com"]
# Cheap state reads (rounds/currentEpoch) can use any fast node.
RPCS = LOG_RPCS + ["https://bsc-dataseed1.defibit.io/", "https://bsc-dataseed1.ninicoin.io/"]
FEE = 0.97


def _w3(rpc):
    w = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 20}))
    w.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    return w


_pool = [_w3(r) for r in RPCS]           # all nodes (cheap state reads)
_log_pool = [_w3(r) for r in LOG_RPCS]   # only getLogs-capable nodes
from config import PREDICTION_ABI
_contract = _pool[0].eth.contract(address=Web3.to_checksum_address(PRED), abi=PREDICTION_ABI)


def fetch_round(ep, wi):
    w = _pool[wi % len(_pool)]
    try:
        c = w.eth.contract(address=Web3.to_checksum_address(PRED), abi=PREDICTION_ABI)
        d = c.functions.rounds(ep).call()
        lock, close = d[4] / 1e8, d[5] / 1e8
        if not (d[13] and lock > 0 and close > 0):
            return None
        return {"epoch": ep, "lock_ts": d[2], "final_bull": d[9] / 1e18,
                "final_bear": d[10] / 1e18, "lock": lock, "close": close,
                "outcome": "UP" if close > lock else ("DOWN" if close < lock else "TIE")}
    except Exception:
        return None


import time as _time


def fetch_logs(rd, lock_block, span, wi):
    """getLogs for this epoch (retried across RPCs); list of (block, side, amount)."""
    ep_topic = "0x" + f"{rd['epoch']:064x}"
    b0, b1 = lock_block - span, lock_block + 10
    addr = Web3.to_checksum_address(PRED)
    for attempt in range(len(_log_pool) * 3):
        w = _log_pool[(wi + attempt) % len(_log_pool)]
        out, ok = [], True
        for side, topic in (("UP", BULL), ("DOWN", BEAR)):
            try:
                logs = w.eth.get_logs({"address": addr, "fromBlock": b0, "toBlock": b1,
                                       "topics": [topic, None, ep_topic]})
                for l in logs:
                    out.append((l["blockNumber"], side, int(l["data"].hex(), 16) / 1e18))
            except Exception:
                ok = False
                break
        if ok:
            return out
        _time.sleep(0.1)
    return None


def main(n, cutoffs):
    nowblk = _pool[0].eth.block_number
    t_now = _pool[0].eth.get_block(nowblk)["timestamp"]
    t_old = _pool[0].eth.get_block(nowblk - 8000)["timestamp"]
    bt = (t_now - t_old) / 8000.0
    cur = _contract.functions.currentEpoch().call()
    print(f"BSC block time {bt:.3f}s | currentEpoch {cur} | reconstructing {n} rounds...")

    epochs = list(range(cur - n - 2, cur - 2))
    rounds = {}
    with ThreadPoolExecutor(max_workers=10) as p:
        futs = {p.submit(fetch_round, e, i): e for i, e in enumerate(epochs)}
        for f in as_completed(futs):
            r = f.result()
            if r:
                rounds[r["epoch"]] = r
    items = [rounds[e] for e in sorted(rounds) if rounds[e]["outcome"] != "TIE"]
    print(f"  resolved rounds: {len(items)} — fetching bet logs...")

    span = int(330 / bt)        # ~330s round / block time, with margin
    logs = {}
    done = 0
    with ThreadPoolExecutor(max_workers=5) as p:
        futs = {}
        for i, r in enumerate(items):
            lock_block = nowblk - int((t_now - r["lock_ts"]) / bt)
            futs[p.submit(fetch_logs, r, lock_block, span, i)] = (r["epoch"], lock_block)
        for f in as_completed(futs):
            ep, lb = futs[f]
            res = f.result()
            if res is not None:
                logs[ep] = (lb, res)
            done += 1
            if done % 100 == 0:
                print(f"    logs {done}/{len(items)}  ({len(logs)} ok)", flush=True)

    # validate reconstruction vs chain
    val_ok = val_n = 0
    for r in items:
        if r["epoch"] not in logs:
            continue
        lb, evs = logs[r["epoch"]]
        rb = sum(a for _, s, a in evs if s == "UP")
        rr = sum(a for _, s, a in evs if s == "DOWN")
        if abs(rb - r["final_bull"]) < 0.02 and abs(rr - r["final_bear"]) < 0.02:
            val_ok += 1
        val_n += 1
    print(f"  reconstruction validated on {val_ok}/{val_n} rounds "
          f"(final pool matches chain)\n")

    print("=" * 76)
    print("  VALUE RULE ON HONEST PRE-LOCK DATA — decide on pre-lock pool, pay final odds")
    print("=" * 76)
    for cutoff in cutoffs:
        rows = []
        cut_blocks = int(cutoff / bt)
        for r in items:
            if r["epoch"] not in logs:
                continue
            lb, evs = logs[r["epoch"]]
            cb = lb - cut_blocks
            pb = sum(a for blk, s, a in evs if s == "UP" and blk <= cb)
            pr = sum(a for blk, s, a in evs if s == "DOWN" and blk <= cb)
            pt = pb + pr
            ft = r["final_bull"] + r["final_bear"]
            if pt < 0.05 or ft <= 0:
                continue                       # too little pre-lock liquidity to read
            pre_bull_sh = pb / pt
            fin_bull_sh = r["final_bull"] / ft
            rows.append({"pre": pre_bull_sh, "fin": fin_bull_sh, "ft": ft,
                         "fb": r["final_bull"], "fr": r["final_bear"], "out": r["outcome"]})
        if not rows:
            print(f"  cutoff T-{cutoff}s: no usable rounds"); continue

        # drift + flip metrics
        drift = st.median(abs(x["pre"] - x["fin"]) * 100 for x in rows)
        flip = sum(1 for x in rows if (x["pre"] < 0.5) != (x["fin"] < 0.5)) / len(rows) * 100

        # value rule: bet the PRE-LOCK underdog, but only when its pre share is 35-48%
        def run(lo, hi):
            w = t = 0
            net = 0.0
            for x in rows:
                side = "UP" if x["pre"] < 0.5 else "DOWN"      # pre-lock minority
                sh = x["pre"] if side == "UP" else (1 - x["pre"])
                if not (lo <= sh <= hi):
                    continue
                t += 1
                won = (side == x["out"])
                win_pool = x["fb"] if side == "UP" else x["fr"]
                mult = (x["ft"] * FEE / win_pool) if win_pool > 0 else 1.94
                net += (mult - 1) if won else -1.0
                w += won
            return w, t, net

        import math
        def pv(w, t):
            if not t:
                return 1.0
            z = (w - 0.5 * t) / math.sqrt(0.25 * t)
            return 0.5 * math.erfc(z / math.sqrt(2))

        print(f"\n  ── cutoff T-{cutoff}s ── (median pre→final drift {drift:.1f} pts | "
              f"side-flip {flip:.0f}% of rounds)")
        print(f"  {'pre-lock band':<18}{'bets':>6}{'win%':>8}{'ROI/bet':>9}{'p(skill)':>10}")
        for lo, hi, lab in [(0.0, 0.5, "any underdog"),
                            (0.35, 0.48, "35-48% (sweet)"),
                            (0.42, 0.50, "42-50%")]:
            w, t, net = run(lo, hi)
            if not t:
                continue
            p = pv(w, t)
            sig = "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.1 else ""
            print(f"  {lab:<18}{t:>6}{w/t*100:>7.1f}%{net/t*100:>8.2f}%{p:>9.3f}{sig}")
    print("\n  flip% = how often the pre-lock underdog is the FINAL favorite (edge-killer).")
    print("  Need: ROI/bet > 0 with p < 0.05 at a realistic cutoff (T-2/T-3s).")
    print("=" * 76)


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 800
    cutoffs = [float(x) for x in sys.argv[2:]] or [2.0, 3.0, 5.0]
    main(n, cutoffs)
