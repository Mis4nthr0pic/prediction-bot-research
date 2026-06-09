"""
H4 — the HONEST pre-lock value analysis, on the only decide-time data we have:
  • pool_snapshots  — collector rows: pool at ~T-2s + final pool + outcome
  • snipe_paper     — the live paper-sniper's actual forward-test bets

This is the dataset class that can validate (or kill) the bot-#1-style value
edge. Everything here is decide-time observable by construction.

Reports:
  1. Sample sizes (the first honesty gate: n≥150 or it's a progress report).
  2. Pre→final drift + side-flip rate (the edge-killer measurements).
  3. Underdog rules on PRE-LOCK shares, paid at FINAL odds: any-underdog,
     35–48% band, ≥2.1x implied, + share-band grid.
  4. Conditioning the band on prior-round features (vol, prior outcome,
     pool size) — the "selective fading" hypothesis, sample permitting.
  5. snipe_paper forward-test scoreboard.

Run:  python3 -m research.h4_prelock
"""
import math
import sqlite3
import statistics as st

from research.common import DB_PATH, FEE, bh_fdr

MIN_N = 150


def binom_p(w, n):
    if not n:
        return 1.0
    z = (w - 0.5 * n) / math.sqrt(0.25 * n)
    return 0.5 * math.erfc(z / math.sqrt(2))


def payout(total, side_amt):
    return (total * FEE / side_amt) if (side_amt > 0 and total > 0) else 1.94


def main():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    snaps = [dict(r) for r in conn.execute(
        "SELECT * FROM pool_snapshots WHERE resolved=1 AND outcome IN ('UP','DOWN') "
        "AND pre_total > 0 ORDER BY epoch")]
    print("=" * 90)
    print(f"  H4 HONEST PRE-LOCK VALUE — {len(snaps)} resolved snapshots")
    print("=" * 90)

    if snaps:
        secs = [s["secs_to_lock"] for s in snaps if s["secs_to_lock"] is not None]
        print(f"  snapshot timing: median T-{st.median(secs):.1f}s "
              f"(range {min(secs):.1f}–{max(secs):.1f}s)")
        # 2. drift + flip
        drifts, flips = [], 0
        for s in snaps:
            ft = s["final_total"] or (s["final_bull"] + s["final_bear"])
            if not ft:
                continue
            fsh = s["final_bull"] / ft
            drifts.append(abs(s["pre_bull_pct"] - fsh) * 100)
            if (s["pre_bull_pct"] < 0.5) != (fsh < 0.5):
                flips += 1
        print(f"  pre→final drift: median {st.median(drifts):.1f} pts | "
              f"p90 {sorted(drifts)[int(len(drifts)*0.9)]:.1f} pts | "
              f"side flips {flips}/{len(snaps)} ({flips/len(snaps)*100:.0f}%)")

        # 3. underdog rules on PRE-LOCK shares, paid at FINAL odds
        def run(filt, label):
            w = n = 0
            net = 0.0
            for s in snaps:
                side = "UP" if s["pre_bull_pct"] < 0.5 else "DOWN"
                sh = s["pre_bull_pct"] if side == "UP" else 1 - s["pre_bull_pct"]
                if not filt(s, side, sh):
                    continue
                n += 1
                ft = s["final_total"] or (s["final_bull"] + s["final_bear"])
                fside = s["final_bull"] if side == "UP" else s["final_bear"]
                if side == s["outcome"]:
                    net += payout(ft, fside) - 1
                    w += 1
                else:
                    net -= 1.0
            return label, n, w, net

        grid = [
            run(lambda s, sd, sh: True, "any pre-lock underdog"),
            run(lambda s, sd, sh: 0.35 <= sh < 0.48, "band 35-48% (bot1 sweet)"),
            run(lambda s, sd, sh: payout(s["pre_total"],
                s["pre_bull"] if sd == "UP" else s["pre_bear"]) >= 2.1,
                "pre-implied ≥2.1x"),
        ] + [run(lambda s, sd, sh, lo=lo, hi=hi: lo <= sh < hi, f"share {lo:.2f}-{hi:.2f}")
             for lo, hi in [(0.20, 0.35), (0.35, 0.42), (0.42, 0.48), (0.48, 0.50)]]
        ps = [binom_p(w, n) for _, n, w, _ in grid]
        adj = bh_fdr(ps)
        print(f"\n  {'rule (decide on PRE-LOCK, paid FINAL)':<38}{'n':>6}{'win%':>8}"
              f"{'ROI/bet':>9}{'p':>8}{'p.adj':>8}")
        print("  " + "-" * 78)
        for (label, n, w, net), p, a in zip(grid, ps, adj):
            if n == 0:
                continue
            gate = "" if n >= MIN_N else "  (n<150 — not evidence yet)"
            print(f"  {label:<38}{n:>6}{w/n*100:>7.1f}%{net/n*100:>8.2f}%"
                  f"{p:>8.3f}{a:>8.3f}{gate}")
    else:
        print("  no resolved snapshots yet — keep the collector running")

    # 5. snipe_paper forward test
    try:
        rows = conn.execute("SELECT won, pnl_units, payout_mult, entry_share, "
                            "secs_to_lock FROM snipe_paper WHERE resolved=1 AND "
                            "outcome IN ('UP','DOWN') AND side!='SKIP'").fetchall()
    except sqlite3.OperationalError:
        rows = []
    print(f"\n  ── snipe_paper forward test (live decide-time, OUR latency) ──")
    if rows:
        n = len(rows)
        w = sum(r["won"] for r in rows)
        net = sum(r["pnl_units"] for r in rows)
        p = binom_p(w, n)
        print(f"  n={n}  win {w/n*100:.1f}%  avg payout "
              f"{st.mean(r['payout_mult'] for r in rows):.2f}x  ROI/bet {net/n*100:+.2f}%  "
              f"net {net:+.2f}u  p={p:.3f}")
        if n < MIN_N:
            print(f"  ⏳ below the n≥{MIN_N} evidence bar — {MIN_N - n} more resolved "
                  f"paper bets needed before this counts as evidence")
        # band split
        for lo, hi in [(0.0, 0.35), (0.35, 0.42), (0.42, 0.48)]:
            g = [r for r in rows if lo <= (r["entry_share"] or 0) < hi]
            if g:
                gn, gw = len(g), sum(r["won"] for r in g)
                gnet = sum(r["pnl_units"] for r in g)
                print(f"    entry share {lo:.2f}-{hi:.2f}: n={gn} win {gw/gn*100:.0f}% "
                      f"ROI {gnet/gn*100:+.1f}%")
    else:
        print("  no resolved paper bets yet")
    conn.close()
    print("\n  Verdict rule: deployable only if PRE-LOCK-decided ROI>0, p<0.05, n≥150,")
    print("  and the snipe_paper forward test (our real latency) agrees.")
    print("=" * 90)


if __name__ == "__main__":
    main()
