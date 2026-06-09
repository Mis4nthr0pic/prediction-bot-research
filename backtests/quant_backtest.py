"""
Quant backtest harness for PancakeSwap Prediction — honest edition.

Reads resolved rounds from rounds_cache and evaluates strategies with:
  • pool-aware pari-mutuel payouts (3% fee) minus gas
  • walk-forward train/test split (overfitting check)
  • Monte-Carlo significance vs random side-selection on the same rounds
  • ½-Kelly compounding sim -> P(reach 1 BNB) / P(ruin) / time-to-target

KEY HONESTY CAVEATS (printed in the report too):
  1. Pool-based ("value") strategies use the FINAL pool split, which you cannot
     fully see before lock — so their edge here is an OPTIMISTIC upper bound.
  2. Directional strategies (streak/mean-rev) use only PAST outcomes — no lookahead.
  3. Your own stake barely moves the ~2 BNB pools at 0.002 BNB, so slippage is ignored.

Usage:  python3 quant_backtest.py [--start-bank 0.0554] [--bet 0.002] [--kelly 0.5]
"""
import argparse
import random
import statistics as st

import db

random.seed(42)

FEE = 0.97               # 1 - 3% treasury
GAS_BNB = 0.0000175      # ~300k gas * 0.05 gwei, BSC (≈ negligible)
MIN_BET = 0.001          # contract minimum
MAX_BET = 0.1


# ── Data ───────────────────────────────────────────────────────

def load_rounds():
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT epoch, lock_price, close_price, bull_amount, bear_amount, "
        "total_amount, outcome FROM rounds_cache "
        "WHERE outcome IN ('UP','DOWN') ORDER BY epoch ASC").fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["bull_amount"] = d["bull_amount"] or 0.0
        d["bear_amount"] = d["bear_amount"] or 0.0
        d["total_amount"] = d["total_amount"] or (d["bull_amount"] + d["bear_amount"])
        d["lock_price"] = d["lock_price"] or 0.0
        d["close_price"] = d["close_price"] or 0.0
        out.append(d)
    return out


def payout_mult(rd, side):
    """Gross pari-mutuel multiplier for betting `side` on round rd."""
    bull, bear, tot = rd["bull_amount"], rd["bear_amount"], rd["total_amount"]
    win = bull if side == "UP" else bear
    if win <= 0 or tot <= 0:
        return 1.94
    return tot * FEE / win


def base_rate(rounds):
    up = sum(1 for r in rounds if r["outcome"] == "UP")
    return up / len(rounds) if rounds else 0.5


# ── Strategies: each returns a list of (index, side) bets ──────
# Only info available before round i is used, EXCEPT value_* which use round i's
# own (final) pool — flagged as optimistic.

def _opp(d):
    return "DOWN" if d == "UP" else "UP"


def streak_reversal(rounds, n):
    bets = []
    for i in range(n, len(rounds)):
        window = rounds[i - n:i]
        dirs = [w["outcome"] for w in window]
        if len(set(dirs)) != 1:
            continue
        # exactly-n: the round before the window must differ (once per streak)
        if i - n - 1 >= 0 and rounds[i - n - 1]["outcome"] == dirs[0]:
            continue
        bets.append((i, _opp(dirs[0])))
    return bets


def streak_follow(rounds, n):
    bets = []
    for i in range(n, len(rounds)):
        dirs = [w["outcome"] for w in rounds[i - n:i]]
        if len(set(dirs)) != 1:
            continue
        if i - n - 1 >= 0 and rounds[i - n - 1]["outcome"] == dirs[0]:
            continue
        bets.append((i, dirs[0]))     # bet WITH the streak
    return bets


def mean_reversion(rounds, thresh=0.3):
    """Fade the previous round's % move (lock->close)."""
    bets = []
    for i in range(1, len(rounds)):
        prev = rounds[i - 1]
        if prev["lock_price"] <= 0:
            continue
        mv = (prev["close_price"] - prev["lock_price"]) / prev["lock_price"] * 100
        if abs(mv) >= thresh:
            bets.append((i, "DOWN" if mv > 0 else "UP"))
    return bets


def value_side(rounds, mode, p_up=0.5, min_payout=0.0, ev_margin=0.0):
    """Pool-odds strategies. mode: 'underdog' | 'favorite' | 'ev'.
    p_up: assumed P(UP). LOOKAHEAD on the final pool (optimistic)."""
    bets = []
    for i, rd in enumerate(rounds):
        bull, bear, tot = rd["bull_amount"], rd["bear_amount"], rd["total_amount"]
        if tot <= 0 or bull <= 0 or bear <= 0:
            continue
        pay_up, pay_dn = payout_mult(rd, "UP"), payout_mult(rd, "DOWN")
        if mode == "favorite":
            side = "UP" if bull >= bear else "DOWN"
            if max(pay_up, pay_dn) and min(pay_up, pay_dn) < min_payout:
                pass
            bets.append((i, side))
        elif mode == "underdog":
            side = "UP" if bull < bear else "DOWN"      # minority side
            pay = pay_up if side == "UP" else pay_dn
            if pay >= min_payout:
                bets.append((i, side))
        elif mode == "ev":
            ev_up = p_up * pay_up - 1
            ev_dn = (1 - p_up) * pay_dn - 1
            if max(ev_up, ev_dn) > ev_margin:
                bets.append((i, "UP" if ev_up >= ev_dn else "DOWN"))
    return bets


def always(rounds, side):
    return [(i, side) for i in range(len(rounds))]


# ── Simulation ─────────────────────────────────────────────────

def sim_flat(rounds, bets, stake):
    """Flat-stake equity sim. Returns metrics dict + per-bet returns (unit)."""
    bank = 0.0
    peak = 0.0
    max_dd = 0.0
    wins = 0
    rets = []          # per-bet net in *stake units* (for bootstrap)
    for i, side in bets:
        rd = rounds[i]
        won = (side == rd["outcome"])
        if won:
            m = payout_mult(rd, side)
            net = stake * (m - 1) - GAS_BNB
            rets.append((m, True))
            wins += 1
        else:
            net = -stake - GAS_BNB
            rets.append((0.0, False))
        bank += net
        peak = max(peak, bank)
        max_dd = max(max_dd, peak - bank)
    n = len(bets)
    return {
        "bets": n, "wins": wins, "losses": n - wins,
        "win_rate": wins / n * 100 if n else 0,
        "net_bnb": bank, "roi_per_bet": (bank / (stake * n) * 100) if n else 0,
        "max_dd_bnb": max_dd,
    }, rets


def walk_forward(rounds, strat_fn, stake, split=0.7):
    cut = int(len(rounds) * split)
    train, test = rounds[:cut], rounds[cut:]
    tr, _ = sim_flat(train, strat_fn(train), stake)
    te, _ = sim_flat(test, strat_fn(test), stake)
    return tr, te


def monte_carlo_significance(rounds, bets, stake, trials=5000):
    """Null = random side on the SAME rounds. p = P(random net >= strategy net)."""
    actual, _ = sim_flat(rounds, bets, stake)
    idxs = [i for i, _ in bets]
    ge = 0
    for _ in range(trials):
        bank = 0.0
        for i in idxs:
            rd = rounds[i]
            side = "UP" if random.random() < 0.5 else "DOWN"
            if side == rd["outcome"]:
                bank += stake * (payout_mult(rd, side) - 1) - GAS_BNB
            else:
                bank += -stake - GAS_BNB
        if bank >= actual["net_bnb"]:
            ge += 1
    return ge / trials


import math


def _optimal_kelly(returns):
    """Full-Kelly fraction that maximizes expected log-growth over the empirical
    per-bet return distribution (returns = list of per-unit returns). Searches
    f in [0,1). Negative-edge distributions peak at f=0 (don't bet)."""
    best_f, best_g = 0.0, -1e18
    f = 0.0
    while f < 0.99:
        g = sum(math.log(1 + f * r) for r in returns) / len(returns)
        if g > best_g:
            best_g, best_f = g, f
        f += 0.005
    return best_f, best_g


def kelly_ruin(rets, start_bank, target=1.0, kelly=0.5, paths=3000, max_steps=30000):
    """Honest fractional-Kelly path sim. The bet FRACTION is fixed from the
    strategy's aggregate edge (no per-bet lookahead). Zero/negative edge => f=0
    => the correct answer is 'do not deploy', not 'grow to target'."""
    if not rets:
        return None
    returns = [(m - 1) if won else -1.0 for m, won in rets]
    ev_unit = sum(returns) / len(returns)            # mean per-bet return (stake units)
    f_full, log_g = _optimal_kelly(returns)
    f_use = f_full * kelly
    res = {"ev_unit": ev_unit, "kelly_full": f_full, "kelly_used": f_use, "log_growth": log_g}
    if f_use < 0.005:                                # no exploitable edge
        res.update({"p_reach": 0.0, "p_ruin": None, "median_steps": None,
                    "median_dd": None, "no_edge": True})
        return res
    reached = ruined = 0
    steps, dds = [], []
    for _ in range(paths):
        bank, peak, mdd = start_bank, start_bank, 0.0
        for step in range(max_steps):
            if bank < MIN_BET:
                ruined += 1; break
            size = min(max(bank * f_use, MIN_BET), MAX_BET)
            mult, won = rets[random.randrange(len(rets))]
            bank += size * (mult - 1) if won else -size
            peak = max(peak, bank)
            if peak > 0:
                mdd = max(mdd, (peak - bank) / peak * 100)
            if bank >= target:
                reached += 1; steps.append(step + 1); break
        dds.append(mdd)
    res.update({"p_reach": reached / paths * 100, "p_ruin": ruined / paths * 100,
                "median_steps": st.median(steps) if steps else None,
                "median_dd": st.median(dds), "no_edge": False})
    return res


# ── Runner ─────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-bank", type=float, default=0.0554)
    ap.add_argument("--bet", type=float, default=0.002)
    ap.add_argument("--kelly", type=float, default=0.5)
    ap.add_argument("--target", type=float, default=1.0)
    args = ap.parse_args()

    rounds = load_rounds()
    if len(rounds) < 100:
        print(f"Only {len(rounds)} rounds cached — run fetch_rounds.py first.")
        return
    br = base_rate(rounds)
    print("=" * 78)
    print(f"  QUANT BACKTEST — {len(rounds)} rounds (epochs {rounds[0]['epoch']}–{rounds[-1]['epoch']})")
    print(f"  Base rate: UP {br*100:.2f}% / DOWN {(1-br)*100:.2f}% | "
          f"start {args.start_bank} BNB, flat {args.bet} BNB, ½-Kelly={args.kelly}")
    print("=" * 78)

    strategies = {
        "always_UP":        lambda r: always(r, "UP"),
        "always_DOWN":      lambda r: always(r, "DOWN"),
        "streak_rev_N2":    lambda r: streak_reversal(r, 2),
        "streak_rev_N3":    lambda r: streak_reversal(r, 3),
        "streak_rev_N4":    lambda r: streak_reversal(r, 4),
        "streak_follow_N2": lambda r: streak_follow(r, 2),
        "mean_rev_0.3":     lambda r: mean_reversion(r, 0.3),
        "value_favorite":   lambda r: value_side(r, "favorite"),
        "value_underdog":   lambda r: value_side(r, "underdog"),
        "value_underdog_2.1": lambda r: value_side(r, "underdog", min_payout=2.1),
        "value_ev@baserate": lambda r: value_side(r, "ev", p_up=br, ev_margin=0.0),
    }

    rows = []
    for name, fn in strategies.items():
        bets = fn(rounds)
        if not bets:
            continue
        full, rets = sim_flat(rounds, bets, args.bet)
        tr, te = walk_forward(rounds, fn, args.bet)
        pval = monte_carlo_significance(rounds, bets, args.bet, trials=3000)
        rows.append((name, full, tr, te, pval, rets))

    # ── Report: full-sample + walk-forward + significance ──
    print(f"\n  {'Strategy':<20}{'Bets':>6}{'Win%':>7}{'ROI/bet':>9}{'Net BNB':>9}"
          f"{'MaxDD':>8}{'OOS Win%':>9}{'OOS ROI':>8}{'p-val':>7}")
    print("  " + "-" * 91)
    for name, full, tr, te, pval, rets in sorted(rows, key=lambda x: -x[1]["net_bnb"]):
        sig = "***" if pval < 0.01 else "**" if pval < 0.05 else "*" if pval < 0.1 else ""
        print(f"  {name:<20}{full['bets']:>6}{full['win_rate']:>6.1f}%"
              f"{full['roi_per_bet']:>8.2f}%{full['net_bnb']:>9.3f}"
              f"{full['max_dd_bnb']:>8.3f}{te['win_rate']:>8.1f}%"
              f"{te['roi_per_bet']:>7.1f}%{pval:>7.3f}{sig}")
    print("\n  OOS = out-of-sample (last 30%). p-val: Monte-Carlo vs random side "
          "(*** <0.01, ** <0.05, * <0.10). Lower = more likely a real edge.")

    # ── ½-Kelly analysis (edge -> fraction -> path outcome) ──
    print(f"\n  ── ½-KELLY ANALYSIS (start {args.start_bank} → {args.target} BNB) ──")
    print(f"  {'Strategy':<20}{'EV/bet':>9}{'fullKelly':>10}{'verdict'}")
    print("  " + "-" * 70)
    ranked = sorted(rows, key=lambda x: -x[1]["roi_per_bet"])
    for name, full, tr, te, pval, rets in ranked:
        kr = kelly_ruin(rets, args.start_bank, target=args.target, kelly=args.kelly)
        if not kr:
            continue
        if kr.get("no_edge"):
            verdict = "NO EDGE — Kelly=0, do not deploy (forced betting → ruin)"
        else:
            mb = kr["median_steps"]
            verdict = (f"P(1BNB)={kr['p_reach']:.0f}% P(ruin)={kr['p_ruin']:.0f}% "
                       f"med {mb} bets, maxDD {kr['median_dd']:.0f}%"
                       + ("  ⚠ OOS-negative/overfit" if te["roi_per_bet"] <= 0 else ""))
        print(f"  {name:<20}{kr['ev_unit']*100:>8.2f}%{kr['kelly_full']:>10.3f}  {verdict}")

    print("\n  READ THIS: EV/bet is the realized edge per bet (negative = the 3% rake")
    print("  wins). full-Kelly=0 means there is NO fraction that grows the bankroll —")
    print("  the honest answer is to NOT bet that strategy. value_* use the FINAL pool")
    print("  (lookahead upper bound — real pre-lock edge is worse). Positive OOS on an")
    print("  otherwise-negative strategy = recent-regime luck, not a durable edge.")
    print("=" * 78)


if __name__ == "__main__":
    main()
