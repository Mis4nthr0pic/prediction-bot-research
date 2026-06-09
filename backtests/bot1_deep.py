"""
Deep reverse-engineering of bot #1 (the live value/underdog bettor).

Pulls its on-chain bets (ledger) + round data and answers, specifically:
  1. SELECTION  — which rounds does it bet? (pool-share band, pool size, side)
  2. SIZING     — how big, vs pool / vs imbalance?
  3. EDGE SOURCE — does it WIN MORE than the pool-implied probability? (the only
                   way value betting actually makes money — pure skill check)
  4. RISK       — win rate / ROI by share-band, longest losing streak, max
                  drawdown, worst loss — sized for a SMALL bankroll.

    python3 -m backtests.bot1_deep [address] [n_epochs]
"""
import sys
import statistics as st
from concurrent.futures import ThreadPoolExecutor, as_completed

from backtests.investigate_bot import (ledger_batch, rounds_batch,
                                       _rounds_from_cache, _current_epoch, BATCH)

FEE = 0.97


def gather(addr, n):
    cur = _current_epoch()
    epochs = list(range(cur - n, cur))
    bets = {}
    for _p in range(3):
        miss = [e for e in epochs if e not in bets and e not in getattr(gather, "_seen", set())]
        b = [epochs[i:i + BATCH] for i in range(0, len(epochs), BATCH)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(ledger_batch, x, addr, i): i for i, x in enumerate(b)}
            for f in as_completed(futs):
                bets.update(f.result())
        break
    be = sorted(bets)
    rounds = _rounds_from_cache(be)
    missing = [e for e in be if e not in rounds]
    if missing:
        mb = [missing[i:i + BATCH] for i in range(0, len(missing), BATCH)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(rounds_batch, x, i): i for i, x in enumerate(mb)}
            for f in as_completed(futs):
                rounds.update(f.result())
    rows = []
    for ep in be:
        b, rd = bets[ep], rounds.get(ep)
        if not rd or not rd["oracle"] or rd["lock"] <= 0 or rd["close"] <= 0:
            continue
        total = rd["total"] or (rd["bull"] + rd["bear"])
        if total <= 0:
            continue
        side = "UP" if b["position"] == 0 else "DOWN"
        my_pool = rd["bull"] if side == "UP" else rd["bear"]
        share = my_pool / total
        winner = "UP" if rd["close"] > rd["lock"] else ("DOWN" if rd["close"] < rd["lock"] else "TIE")
        if winner == "TIE":
            continue
        won = (side == winner)
        mult = (total * FEE / my_pool) if my_pool > 0 else 1.94
        rows.append({"epoch": ep, "side": side, "amount": b["amount"], "total": total,
                     "share": share, "won": won, "mult": mult,
                     "ret": (mult - 1) if won else -1.0})
    return rows


def band(share):
    if share < 0.35: return "<35% (deep dog)"
    if share < 0.42: return "35-42%"
    if share < 0.48: return "42-48%"
    if share < 0.52: return "~50% (even)"
    return ">52% (favorite)"


def main(addr, n):
    rows = gather(addr, n)
    if not rows:
        print("no resolved bets found"); return
    N = len(rows)
    wins = sum(r["won"] for r in rows)
    net = sum(r["ret"] for r in rows)  # in stake units
    shares = [r["share"] for r in rows]
    sizes = [r["amount"] for r in rows]
    up = sum(1 for r in rows if r["side"] == "UP")

    print("=" * 72)
    print(f"  BOT #1 DEEP TEARDOWN — {addr}")
    print(f"  {N} resolved bets")
    print("=" * 72)
    print(f"  Win rate:        {wins/N*100:.2f}%  ({wins}W/{N-wins}L)")
    print(f"  Net (stake-units): {net:+.2f}  =>  ROI/bet {net/N*100:+.2f}%")
    print(f"  Side: {up} UP / {N-up} DOWN  ({up/N*100:.0f}% UP — directional lean?)")

    # ── EDGE SOURCE: win rate vs pool-IMPLIED probability ──
    implied = st.mean(shares)          # crowd's avg prob for its side
    actual = wins / N
    print(f"\n  ── EDGE SOURCE (the crucial test) ──")
    print(f"  Avg pool share of its side (crowd-implied P(win)): {implied*100:.1f}%")
    print(f"  Actual win rate:                                   {actual*100:.1f}%")
    edge = (actual - implied) * 100
    print(f"  SELECTION SKILL = {edge:+.1f} pts  -> "
          f"{'REAL skill (wins more than the crowd prices)' if edge>1 else 'NO skill — just collecting variance'}")

    # ── SELECTION: share-band distribution ──
    print(f"\n  ── SELECTION (which rounds it bets) ──")
    from collections import Counter
    bc = Counter(band(r["share"]) for r in rows)
    order = ["<35% (deep dog)", "35-42%", "42-48%", "~50% (even)", ">52% (favorite)"]
    print(f"  {'share band':<18}{'bets':>6}{'%':>6}{'win%':>8}{'ROI/bet':>10}{'avg size':>10}")
    for bnd in order:
        grp = [r for r in rows if band(r["share"]) == bnd]
        if not grp:
            continue
        w = sum(g["won"] for g in grp)
        roi = sum(g["ret"] for g in grp) / len(grp) * 100
        print(f"  {bnd:<18}{len(grp):>6}{bc[bnd]/N*100:>5.0f}%{w/len(grp)*100:>7.1f}%"
              f"{roi:>9.2f}%{st.mean(g['amount'] for g in grp):>9.4f}")
    print(f"  Pool size: median {st.median(r['total'] for r in rows):.2f} BNB "
          f"(min {min(r['total'] for r in rows):.2f}, max {max(r['total'] for r in rows):.2f})")

    # ── SIZING ──
    print(f"\n  ── SIZING ──")
    print(f"  Bet size: median {st.median(sizes):.4f} BNB, mean {st.mean(sizes):.4f}, "
          f"range {min(sizes):.4f}-{max(sizes):.4f}")
    # correlation of size with imbalance (does it bet more on deeper dogs?)
    try:
        import statistics
        cor = _corr([1 - r["share"] for r in rows], sizes)
        print(f"  corr(size, opponent-share): {cor:+.2f}  "
              f"({'sizes UP on bigger favorites/edges' if cor>0.15 else 'size ~independent of imbalance'})")
    except Exception:
        pass

    # ── RISK (for a small bank) ──
    print(f"\n  ── RISK (sized for a SMALL bank) ──")
    # longest losing streak + max drawdown in stake units
    cum, peak, mdd, streak, maxstreak = 0.0, 0.0, 0.0, 0, 0
    for r in rows:
        cum += r["ret"]
        peak = max(peak, cum)
        mdd = max(mdd, peak - cum)
        streak = streak + 1 if not r["won"] else 0
        maxstreak = max(maxstreak, streak)
    print(f"  Longest losing streak:  {maxstreak} bets in a row")
    print(f"  Max drawdown:           {mdd:.1f} stake-units "
          f"(= {mdd:.0f}x your bet size; at 0.005 BNB that's {mdd*0.005:.3f} BNB underwater)")
    print(f"  Worst single loss:      -1 stake unit (you lose the whole stake ~{(N-wins)/N*100:.0f}% of bets)")
    print(f"  Win payout: median {st.median(r['mult'] for r in rows):.2f}x, "
          f"mean {st.mean(r['mult'] for r in rows):.2f}x")
    print("=" * 72)


def _corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a) ** 0.5
    vb = sum((y - mb) ** 2 for y in b) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


if __name__ == "__main__":
    addr = sys.argv[1] if len(sys.argv) > 1 else "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 12000
    main(addr, n)
