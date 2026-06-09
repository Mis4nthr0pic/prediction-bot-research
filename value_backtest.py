"""
Value-betting backtest on HONEST pre-lock pool data (pool_snapshots).

Decision is made on the PRE-LOCK pool (what you can actually see ~seconds before
lock); payout is the FINAL pool odds (what you'd actually be paid). Compares
against the final-pool decision (lookahead) to show how much edge is real vs an
artifact of seeing the final pool.

Run after collecting data:
    python3 -m backtests.collect_pool_snapshots   # gather data (let it run)
    python3 -m backtests.value_backtest
"""
import math
import random

import db

random.seed(7)
FEE = 0.97
GAS = 0.0000175
MIN_N = 200          # need at least this many resolved snapshots to trust results


def payout(total, side_amt):
    return (total * FEE / side_amt) if (side_amt > 0 and total > 0) else 1.94


def sim(snaps, decide):
    """decide(s) -> 'UP'/'DOWN'/None using whatever pool the caller exposes.
    Payout always from the FINAL pool (what you'd actually receive)."""
    rets, wins, n = [], 0, 0
    for s in snaps:
        side = decide(s)
        if not side:
            continue
        n += 1
        ft = s["final_total"] or (s["final_bull"] + s["final_bear"])
        fside = s["final_bull"] if side == "UP" else s["final_bear"]
        if side == s["outcome"]:
            m = payout(ft, fside)
            rets.append(m - 1)
            wins += 1
        else:
            rets.append(-1.0)
    ev = sum(rets) / len(rets) if rets else 0.0
    return {"bets": n, "wins": wins, "win_rate": wins / n * 100 if n else 0,
            "roi_per_bet": ev * 100, "rets": rets}


def opt_kelly(rets):
    if not rets:
        return 0.0
    best_f, best_g = 0.0, -1e18
    f = 0.0
    while f < 0.99:
        g = sum(math.log(1 + f * r) for r in rets) / len(rets)
        if g > best_g:
            best_g, best_f = g, f
        f += 0.005
    return best_f


def mc_pvalue(snaps, decide, trials=3000):
    """Null: random side on the bet rounds, paid at final odds."""
    base = sim(snaps, decide)
    actual = sum(base["rets"])
    picks = [s for s in snaps if decide(s)]
    ge = 0
    for _ in range(trials):
        tot = 0.0
        for s in picks:
            side = "UP" if random.random() < 0.5 else "DOWN"
            ft = s["final_total"] or (s["final_bull"] + s["final_bear"])
            fside = s["final_bull"] if side == "UP" else s["final_bear"]
            tot += (payout(ft, fside) - 1) if side == s["outcome"] else -1.0
        if tot >= actual:
            ge += 1
    return ge / trials


def main():
    db.init_db()
    snaps = [s for s in db.get_pool_snapshots(100000, resolved_only=True)
             if s.get("outcome") in ("UP", "DOWN") and s.get("pre_total")]
    c = db.pool_snapshot_counts()
    print("=" * 74)
    print(f"  VALUE BACKTEST on pre-lock data — {len(snaps)} resolved snapshots "
          f"({c['pending']} awaiting outcome)")
    print("=" * 74)
    if len(snaps) < MIN_N:
        print(f"\n  ⏳ Not enough data yet (have {len(snaps)}, need ≥{MIN_N}).")
        print("     Run the collector for a while:  python3 -m backtests.collect_pool_snapshots")
        print(f"     At ~288 rounds/day, ~{MIN_N} resolved ≈ {MIN_N/288:.1f} day(s).")
        # Still show pool-drift diagnostics if we have a few.
        if snaps:
            _drift_report(snaps)
        return

    # Decisions on PRE-LOCK pool vs FINAL pool (lookahead).
    def underdog_pre(s):
        return "UP" if s["pre_bull"] < s["pre_bear"] else "DOWN"

    def underdog_final(s):
        return "UP" if s["final_bull"] < s["final_bear"] else "DOWN"

    def underdog_pre_thresh(s):
        side = underdog_pre(s)
        amt = s["pre_bull"] if side == "UP" else s["pre_bear"]
        pay = payout(s["pre_total"], amt)
        return side if pay >= 2.1 else None

    rows = [
        ("underdog (PRE-LOCK)", sim(snaps, underdog_pre), mc_pvalue(snaps, underdog_pre)),
        ("underdog≥2.1x (PRE)", sim(snaps, underdog_pre_thresh), mc_pvalue(snaps, underdog_pre_thresh)),
        ("underdog (FINAL/lookahead)", sim(snaps, underdog_final), mc_pvalue(snaps, underdog_final)),
    ]
    print(f"\n  {'Strategy':<28}{'Bets':>6}{'Win%':>7}{'ROI/bet':>9}{'fullKelly':>10}{'p-val':>8}")
    print("  " + "-" * 70)
    for name, r, p in rows:
        sig = "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.1 else ""
        fk = opt_kelly(r["rets"])
        print(f"  {name:<28}{r['bets']:>6}{r['win_rate']:>6.1f}%{r['roi_per_bet']:>8.2f}%"
              f"{fk:>10.3f}{p:>8.3f}{sig}")

    _drift_report(snaps)
    print("\n  PRE-LOCK = honest (decide on what you can see). FINAL = lookahead "
          "(upper bound). If PRE-LOCK ROI > 0 with a low p-val and full-Kelly > 0,")
    print("  THAT is a real, deployable edge. If it's ~0/negative, the value edge "
          "isn't capturable at the bet point.")
    print("=" * 74)


def _drift_report(snaps):
    """How much the favorite share moves between snapshot and lock."""
    drifts = []
    for s in snaps:
        pt = s["pre_total"] or 0
        ft = s["final_total"] or 0
        if pt > 0 and ft > 0:
            drifts.append(abs(s["pre_bull_pct"] - (s["final_bull"] / ft)) * 100)
    if drifts:
        drifts.sort()
        med = drifts[len(drifts) // 2]
        print(f"\n  Pool drift (snapshot→lock): median {med:.1f} pts, "
              f"max {max(drifts):.1f} pts bull-share change.")
        print("  (Large drift = the pre-lock pool is a weak proxy for final odds.)")


if __name__ == "__main__":
    main()
