"""
Shared loaders + honest-stats helpers for the quant research battery.

Conventions (non-negotiable, from the brief):
  • Payouts: realized FINAL-pool pari-mutuel odds net of the 3% fee, minus gas.
    (Final odds are what you're PAID; using them for payout is honest. Using them
    for the DECISION is lookahead — never do that here.)
  • Every test reports: n, win%, ROI/bet, p-value vs the right null.
  • Null for directional rules = random side on the SAME rounds at real odds
    (Monte-Carlo), because pari-mutuel payouts are asymmetric.
  • Multiple testing: Benjamini-Hochberg FDR across each battery.
  • Walk-forward: train = first 60% of epochs, test = last 40%.
"""
import csv
import math
import random
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "pancake_bot.db"
CSV_PATH = ROOT / "data_export" / "rounds_cache.csv"

FEE = 0.97
GAS_BNB = 0.0000175          # ~300k gas @ 0.05 gwei
BET_BNB = 0.002              # reference flat stake (gas/stake ratio matters)
GAS_UNITS = GAS_BNB / BET_BNB  # gas in stake units (~0.875% of stake)


# ── data ─────────────────────────────────────────────────────────

def load_rounds():
    """All resolved rounds, ascending epoch. Source of truth = CSV export
    (stable snapshot, 9,845 rows); falls back to the DB."""
    rows = []
    if CSV_PATH.exists():
        with open(CSV_PATH) as f:
            for r in csv.DictReader(f):
                rows.append({
                    "epoch": int(r["epoch"]),
                    "lock": float(r["lock_price"]),
                    "close": float(r["close_price"]),
                    "bull": float(r["bull_amount"] or 0),
                    "bear": float(r["bear_amount"] or 0),
                    "total": float(r["total_amount"] or 0),
                    "outcome": r["outcome"],
                })
    else:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        for r in conn.execute(
                "SELECT epoch, lock_price, close_price, bull_amount, bear_amount, "
                "total_amount, outcome FROM rounds_cache "
                "WHERE outcome IN ('UP','DOWN') ORDER BY epoch"):
            rows.append({"epoch": r["epoch"], "lock": r["lock_price"] or 0,
                         "close": r["close_price"] or 0, "bull": r["bull_amount"] or 0,
                         "bear": r["bear_amount"] or 0, "total": r["total_amount"] or 0,
                         "outcome": r["outcome"]})
        conn.close()
    rows = [r for r in rows if r["outcome"] in ("UP", "DOWN")]
    rows.sort(key=lambda r: r["epoch"])
    # Backfill the ~26% zero-pool rows (live-recorded epochs) from the chain
    # fetch cache, so payout math uses real pools everywhere it can.
    fill = Path(ROOT / "research" / "lock_ts.csv")
    if fill.exists():
        pools = {}
        with open(fill) as f:
            for r in csv.DictReader(f):
                if r.get("total") and float(r["total"]) > 0:
                    pools[int(r["epoch"])] = (float(r["bull"]), float(r["bear"]),
                                              float(r["total"]))
        for row in rows:
            if row["total"] <= 0 and row["epoch"] in pools:
                row["bull"], row["bear"], row["total"] = pools[row["epoch"]]
    return rows


def payout_mult(rd, side):
    win = rd["bull"] if side == "UP" else rd["bear"]
    if win <= 0 or rd["total"] <= 0:
        return 1.94
    return rd["total"] * FEE / win


# ── per-rule evaluation ──────────────────────────────────────────

def eval_bets(rounds, bets):
    """bets = list of (index_into_rounds, side). Returns full metrics with the
    realized final-odds payout, gas included, in stake units."""
    n = len(bets)
    if n == 0:
        return {"n": 0, "wins": 0, "win_pct": 0.0, "roi": 0.0, "net": 0.0, "rets": []}
    wins = 0
    rets = []
    for i, side in bets:
        rd = rounds[i]
        if side == rd["outcome"]:
            m = payout_mult(rd, side)
            rets.append((m - 1) - GAS_UNITS)
            wins += 1
        else:
            rets.append(-1.0 - GAS_UNITS)
    net = sum(rets)
    return {"n": n, "wins": wins, "win_pct": wins / n * 100,
            "roi": net / n * 100, "net": net, "rets": rets}


def mc_pvalue(rounds, bets, trials=4000, seed=123):
    """P(random-side net >= strategy net) on the SAME rounds at real odds.
    One-sided. This is the correct null for asymmetric pari-mutuel payouts."""
    if not bets:
        return 1.0
    rng = random.Random(seed)
    actual = eval_bets(rounds, bets)["net"]
    idxs = [i for i, _ in bets]
    # precompute payouts for both sides per round
    pays = [(payout_mult(rounds[i], "UP"), payout_mult(rounds[i], "DOWN"),
             rounds[i]["outcome"]) for i in idxs]
    ge = 0
    for _ in range(trials):
        tot = 0.0
        for pu, pd, out in pays:
            if rng.random() < 0.5:
                tot += (pu - 1 - GAS_UNITS) if out == "UP" else (-1 - GAS_UNITS)
            else:
                tot += (pd - 1 - GAS_UNITS) if out == "DOWN" else (-1 - GAS_UNITS)
        if tot >= actual:
            ge += 1
    return max(ge, 1) / trials      # never report p=0 from MC


def analytic_pvalue(rounds, bets):
    """Exact-moments normal approximation of the random-side null on the SAME
    rounds at real odds (each round: win (pay-1) w.p. 0.5 if you randomly pick
    the realized winner, else -1). P(null net >= strategy net), one-sided.
    Matches mc_pvalue to ~±0.01 for n≥30 at a tiny fraction of the cost."""
    if not bets:
        return 1.0
    actual = eval_bets(rounds, bets)["net"]
    mu = var = 0.0
    for i, _ in bets:
        rd = rounds[i]
        pay = payout_mult(rd, rd["outcome"])          # payout of the winning side
        a = (pay - 1) - GAS_UNITS                     # picked winner (p=0.5)
        b = -1.0 - GAS_UNITS                          # picked loser  (p=0.5)
        m = 0.5 * (a + b)
        mu += m
        var += 0.5 * (a - m) ** 2 + 0.5 * (b - m) ** 2
    if var <= 0:
        return 1.0
    z = (actual - mu) / math.sqrt(var)
    return 0.5 * math.erfc(z / math.sqrt(2))


def binom_p(wins, n, p0=0.5):
    """Two-sided-ish (upper tail) binomial p via normal approx w/ continuity."""
    if n == 0:
        return 1.0
    z = (wins - n * p0 - 0.5) / math.sqrt(n * p0 * (1 - p0))
    return 0.5 * math.erfc(z / math.sqrt(2))


def bh_fdr(pvals):
    """Benjamini-Hochberg: returns list of (index, adjusted_p) in original order."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    prev = 1.0
    for rank_from_end in range(m, 0, -1):
        i = order[rank_from_end - 1]
        val = min(prev, pvals[i] * m / rank_from_end)
        adj[i] = val
        prev = val
    return adj


def walk_forward(rounds, rule_fn, split=0.6):
    """rule_fn(rounds_subset) -> bets on that subset. Fit-free rules only
    (no parameters re-estimated), so this is a pure regime-stability check."""
    cut = int(len(rounds) * split)
    a = eval_bets(rounds[:cut], rule_fn(rounds[:cut]))
    b = eval_bets(rounds[cut:], rule_fn(rounds[cut:]))
    return a, b


def fmt_row(name, r, p=None, p_adj=None, oos=None):
    s = f"  {name:<34}{r['n']:>6}{r['win_pct']:>7.1f}%{r['roi']:>8.2f}%"
    if p is not None:
        s += f"{p:>8.3f}"
    if p_adj is not None:
        s += f"{p_adj:>8.3f}"
    if oos is not None:
        s += f"{oos['n']:>6}{oos['win_pct']:>7.1f}%{oos['roi']:>8.2f}%"
    return s


HEADER = (f"  {'rule':<34}{'n':>6}{'win%':>8}{'ROI':>8}{'p':>8}{'p.adj':>8}"
          f"{'nOOS':>6}{'winOOS':>8}{'roiOOS':>8}")


def load_lock_ts():
    """epoch -> (lock_ts, close_ts) from research/lock_ts.csv (fetch_lock_ts.py)."""
    import csv as _csv
    path = ROOT / "research" / "lock_ts.csv"
    out = {}
    if path.exists():
        with open(path) as f:
            for r in _csv.DictReader(f):
                out[int(r["epoch"])] = (int(r["lock_ts"]), int(r["close_ts"]))
    return out
