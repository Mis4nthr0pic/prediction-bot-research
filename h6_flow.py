"""
H5/H6 on the FULL bet-event dataset (bets.csv.gz):

  A. BOT #1 at entry — timing distribution (copyable?), entry share, win vs
     ENTRY-implied prob (its real skill), and selection cracking: what does
     the pre-lock pool look like at T-2s in rounds it ENTERS vs SKIPS?
  B. SHARP-WALLET DISCOVERY (copy/flow hypothesis) — for every wallet with
     ≥150 bets: win% at final odds, ROI, win vs pool-implied (skill), median
     bet timing. BH-FDR across all wallets (hundreds of implicit tests!).
     Then for wallets that are (skilled AND early AND n≥150): the copy rule —
     bet their side at T-2s whenever their bet is visible ≥3s before lock —
     walk-forward tested.

    python3 -m research.h6_flow
"""
import csv
import gzip
import math
import random
import statistics as st

from research.common import (ROOT, load_rounds, load_lock_ts, payout_mult,
                             bh_fdr, GAS_UNITS, FEE)
from research.fetch_bets import ts_to_block, ANCH, OUT as BETS

BOT1 = "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
BLOCK_S = 0.45


def binom_p(w, n, p0=0.5):
    if not n:
        return 1.0
    z = (w - n * p0 - 0.5) / math.sqrt(max(n * p0 * (1 - p0), 1e-9))
    return 0.5 * math.erfc(z / math.sqrt(2))


def load_all():
    anchors = []
    with open(ANCH) as f:
        for r in csv.DictReader(f):
            anchors.append((int(r["ts"]), int(r["block"])))
    anchors.sort()
    ts = load_lock_ts()
    rounds = {r["epoch"]: r for r in load_rounds()}
    by_epoch = {}
    seen = set()
    with gzip.open(BETS, "rt") as f:
        for r in csv.DictReader(f):
            if not r["epoch"].isdigit():     # repeated header from gzip append
                continue
            key = (r["epoch"], r["block"], r["side"], r["amount"], r["sender"])
            if key in seen:        # chunk-resume can rewrite a partial chunk
                continue
            seen.add(key)
            by_epoch.setdefault(int(r["epoch"]), []).append(
                (int(r["block"]), r["side"], float(r["amount"]),
                 r["sender"].lower()))
    # keep only epochs with validated reconstruction + lock block
    keep = {}
    lockblk = {}
    for ep, evs in by_epoch.items():
        rd = rounds.get(ep)
        if not rd or ep not in ts or rd["total"] <= 0:
            continue
        rb = sum(a for _, s, a, _ in evs if s == "UP")
        rr = sum(a for _, s, a, _ in evs if s == "DOWN")
        if abs(rb - rd["bull"]) >= 0.02 or abs(rr - rd["bear"]) >= 0.02:
            continue
        keep[ep] = sorted(evs)
        lockblk[ep] = ts_to_block(anchors, ts[ep][0])
    return keep, lockblk, rounds


def prelock_pool(evs, cb):
    pb = sum(a for blk, s, a, _ in evs if s == "UP" and blk <= cb)
    pr = sum(a for blk, s, a, _ in evs if s == "DOWN" and blk <= cb)
    return pb, pr


def main():
    evs_by_ep, lockblk, rounds = load_all()
    eps = sorted(evs_by_ep)
    print("=" * 96)
    print(f"  H5/H6 FULL-WINDOW FLOW — {len(eps)} validated rounds")
    print("=" * 96)

    # ── A. bot #1 at entry ──
    b1 = []
    for ep in eps:
        for blk, side, amt, snd in evs_by_ep[ep]:
            if snd == BOT1:
                b1.append((ep, blk, side, amt))
    print(f"\n  ── A. BOT #1 — {len(b1)} bets on validated rounds ──")
    if len(b1) >= 30:
        secs = [(lockblk[ep] - blk) * BLOCK_S for ep, blk, _, _ in b1]
        ss = sorted(secs)
        q = lambda x: ss[int(len(ss) * x)]
        print(f"  timing before lock: median {st.median(ss):.1f}s | "
              f"p10 {q(.1):.1f}s | p90 {q(.9):.1f}s | "
              f"≥3s (copy-visible): {sum(1 for x in ss if x >= 3)/len(ss)*100:.0f}%")
        wins = 0
        impls = []
        rets = []
        for ep, blk, side, amt in b1:
            rd = rounds[ep]
            pb, pr = prelock_pool(evs_by_ep[ep], blk)        # pool INCL its own bet
            tot = pb + pr
            impls.append((pb if side == "UP" else pr) / tot if tot > 0 else 0.5)
            won = side == rd["outcome"]
            wins += won
            rets.append((payout_mult(rd, side) - 1) if won else -1.0)
        n = len(b1)
        impl = st.mean(impls)
        print(f"  entry share (at its bet): mean {impl*100:.1f}% | win {wins/n*100:.1f}% "
              f"=> skill {(wins/n-impl)*100:+.1f} pts (p={binom_p(wins, n, impl):.3f})")
        print(f"  ROI at final odds: {st.mean(rets)*100:+.2f}%/bet")
        # selection: pre-lock pool state at T-2s, entered vs skipped
        print("\n  selection @T-2s (rounds it bet vs skipped):")
        feats = {"underdog_share": [[], []], "pool_total": [[], []],
                 "n_bets_so_far": [[], []]}
        bet_eps = {ep for ep, _, _, _ in b1}
        for ep in eps:
            cb = lockblk[ep] - int(2 / BLOCK_S)
            pb, pr = prelock_pool(evs_by_ep[ep], cb)
            tot = pb + pr
            if tot <= 0.05:
                continue
            g = 0 if ep in bet_eps else 1
            feats["underdog_share"][g].append(min(pb, pr) / tot)
            feats["pool_total"][g].append(tot)
            feats["n_bets_so_far"][g].append(
                sum(1 for blk, *_ in evs_by_ep[ep] if blk <= cb))
        for k, (a, b) in feats.items():
            if a and b:
                print(f"    {k:<16} entered med {st.median(a):8.3f} | "
                      f"skipped med {st.median(b):8.3f}")

    # ── B. sharp wallets ──
    print(f"\n  ── B. WALLET SWEEP (n≥150 bets, validated rounds) ──")
    by_wallet = {}
    for ep in eps:
        rd = rounds[ep]
        for blk, side, amt, snd in evs_by_ep[ep]:
            by_wallet.setdefault(snd, []).append((ep, blk, side, amt))
    rows = []
    for wlt, bets in by_wallet.items():
        # one decision per epoch (sum same-side; skip wallets that bet both sides)
        per_ep = {}
        skip = set()
        for ep, blk, side, amt in bets:
            if ep in per_ep and per_ep[ep][1] != side:
                skip.add(ep)
            else:
                cur = per_ep.get(ep)
                per_ep[ep] = (max(blk, cur[0]) if cur else blk, side,
                              (cur[2] if cur else 0) + amt)
        per_ep = {ep: v for ep, v in per_ep.items() if ep not in skip}
        if len(per_ep) < 150:
            continue
        wins = 0
        rets = []
        secs = []
        impls = []
        for ep, (blk, side, amt) in per_ep.items():
            rd = rounds[ep]
            won = side == rd["outcome"]
            wins += won
            rets.append((payout_mult(rd, side) - 1) if won else -1.0)
            secs.append((lockblk[ep] - blk) * BLOCK_S)
            fsh = (rd["bull"] if side == "UP" else rd["bear"]) / rd["total"]
            impls.append(fsh)
        n = len(per_ep)
        roi = st.mean(rets) * 100
        impl = st.mean(impls)
        skill = wins / n - impl
        p = binom_p(wins, n, impl)
        rows.append((wlt, n, wins / n * 100, impl * 100, skill * 100, roi,
                     st.median(secs), p))
    print(f"  wallets with ≥150 single-side epochs: {len(rows)}")
    adj = bh_fdr([r[7] for r in rows])
    rows2 = sorted(zip(rows, adj), key=lambda x: x[0][5], reverse=True)
    print(f"  {'wallet':<14}{'n':>6}{'win%':>7}{'impl%':>7}{'skill':>7}{'ROI':>8}"
          f"{'medT-s':>8}{'p':>9}{'p.adj':>8}")
    for (wlt, n, wp, im, sk, roi, med, p), a in rows2[:20]:
        mark = " <== SKILLED" if a < 0.05 and roi > 0 else ""
        print(f"  {wlt[:12]:<14}{n:>6}{wp:>6.1f}%{im:>6.1f}%{sk:>+6.1f}{roi:>+7.2f}%"
              f"{med:>8.1f}{p:>9.4f}{a:>8.4f}{mark}")
    skilled = [(w, n, roi, med, a) for (w, n, wp, im, sk, roi, med, p), a
               in rows2 if a < 0.05 and roi > 0]
    print(f"\n  skilled wallets after BH-FDR: {len(skilled)}")

    # copy rule for each skilled & early wallet
    for wlt, n, roi, med, a in skilled:
        if med < 3:
            print(f"  {wlt[:12]}: skilled but bets at T-{med:.1f}s — NOT copyable")
            continue
        per_ep = {}
        for ep, blk, side, amt in by_wallet[wlt]:
            per_ep.setdefault(ep, (blk, side))
        # copy: bet their side iff their last bet is ≥3s before lock
        rets = []
        wins = 0
        split = eps[int(len(eps) * 0.6)]
        oos_rets = []
        for ep, (blk, side) in sorted(per_ep.items()):
            if (lockblk[ep] - blk) * BLOCK_S < 3:
                continue
            rd = rounds[ep]
            won = side == rd["outcome"]
            ret = ((payout_mult(rd, side) - 1) if won else -1.0) - GAS_UNITS
            rets.append(ret)
            wins += won
            if ep > split:
                oos_rets.append(ret)
        if rets:
            print(f"  COPY {wlt[:12]}: n={len(rets)} win {wins/len(rets)*100:.1f}% "
                  f"ROI {st.mean(rets)*100:+.2f}% | OOS n={len(oos_rets)} "
                  f"ROI {st.mean(oos_rets)*100 if oos_rets else 0:+.2f}%")
    print("=" * 96)


if __name__ == "__main__":
    main()
