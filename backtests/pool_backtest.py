#!/usr/bin/env python3
"""Pool-aware backtest with correct stateful streak tracking.
Uses real payouts where available, 1.95x where not."""

import sqlite3

DB = "/Users/mis4nthr0pic/pancake_bot/pancake_bot.db"
conn = sqlite3.connect(DB)

# Read all resolved rounds
c = conn.execute("SELECT epoch, outcome, bull_amount, bear_amount, total_amount FROM rounds_cache WHERE outcome IS NOT NULL ORDER BY epoch")
rounds_data = [{'epoch': r[0], 'outcome': r[1], 'bull': r[2], 'bear': r[3], 'total': r[4]} for r in c.fetchall()]

print(f"Testing on {len(rounds_data)} resolved rounds\n")

def effective_payout(bull, bear, total, pred):
    """Return actual payout multiplier. If pool data missing, assume 1.95x."""
    if bull and bear and total and bull > 0 and bear > 0:
        if pred == 'UP':
            return (total * 0.95) / bull
        else:
            return (total * 0.95) / bear
    return 1.95  # default when no pool data

results = []

# ── Streak reversal ────────────────────────────────────────────────
for n in [2, 3, 4, 5, 6]:
    bets = 0; wins = 0; total_roi = 0.0
    streak_dir = None; streak_len = 0; since_last_bet = 999

    for idx, r in enumerate(rounds_data):
        outcome = r['outcome']
        if outcome == 'TIE':
            streak_dir = None; streak_len = 0; since_last_bet += 1
            continue

        if outcome == streak_dir:
            streak_len += 1
        else:
            streak_dir = outcome; streak_len = 1; since_last_bet = 0

        since_last_bet += 1
        if streak_len >= n and since_last_bet >= n:
            pred = 'DOWN' if streak_dir == 'UP' else 'UP'
            next_idx = idx + 1
            while next_idx < len(rounds_data):
                nr = rounds_data[next_idx]
                if nr['outcome'] != 'TIE':
                    payout = effective_payout(nr['bull'], nr['bear'], nr['total'], pred)
                    bets += 1
                    if pred == nr['outcome']:
                        wins += 1
                        total_roi += (payout - 1.0)
                    else:
                        total_roi -= 1.0
                    since_last_bet = 0
                    break
                next_idx += 1

    wr = wins/bets*100 if bets else 0
    roi_per_bet = total_roi/bets*100 if bets else 0
    results.append(('streak_rev_N'+str(n), bets, wins, bets-wins, wr, roi_per_bet))
    print(f"  streak_rev_N{n}: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi_per_bet:>+7.2f}% ROI/bet")

# ── Mean reversion ─────────────────────────────────────────────────
for thresh in [0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
    bets = 0; wins = 0; total_roi = 0.0
    last_bet_idx = -999
    for idx in range(1, len(rounds_data)):
        if idx - last_bet_idx < 2:
            continue
        prev = rounds_data[idx-1]
        cur = rounds_data[idx]
        if cur['outcome'] == 'TIE':
            continue
        lock_price = None
        close_price = None
        dr = conn.execute("SELECT lock_price, close_price FROM rounds_cache WHERE epoch=?", (prev['epoch'],)).fetchone()
        if dr and dr[0] and dr[1] and dr[0] > 0:
            lock_price, close_price = dr
        else:
            continue
        change = (close_price - lock_price) / lock_price * 100
        if abs(change) >= thresh:
            pred = 'DOWN' if change > 0 else 'UP'
            payout = effective_payout(cur['bull'], cur['bear'], cur['total'], pred)
            bets += 1
            if pred == cur['outcome']:
                wins += 1
                total_roi += (payout - 1.0)
            else:
                total_roi -= 1.0
            last_bet_idx = idx

    wr = wins/bets*100 if bets else 0
    roi = total_roi/bets*100 if bets else 0
    results.append(('mean_rev_'+str(thresh).replace('.','_'), bets, wins, bets-wins, wr, roi))
    print(f"  mean_rev_{thresh}: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI/bet")

# ── Baselines ─────────────────────────────────────────────────────
for direction in ['UP', 'DOWN']:
    wins = sum(1 for r in rounds_data if r['outcome'] == direction)
    wr = wins/len(rounds_data)*100
    roi = (wins*1.95 - len(rounds_data))/len(rounds_data)*100
    results.append(('always_'+direction, len(rounds_data), wins, len(rounds_data)-wins, wr, roi))
    print(f"  always_{direction}: {len(rounds_data):>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI/bet")

# Print sorted
print(f"\n{'='*65}")
print(f"  POOL-AWARE BACKTEST ({len(rounds_data)} rounds)")
print(f"{'='*65}")
print(f"  {'Variant':<18s} {'Bets':>5s} {'Wins':>4s} {'Loss':>4s} {'Win%':>6s} {'ROI':>8s}")
print(f"  {'─'*47}")
for r in sorted(results, key=lambda x: x[5], reverse=True):
    print(f"  {r[0]:<18s} {r[1]:>5d} {r[2]:>4d} {r[3]:>4d} {r[4]:>5.1f}% {r[5]:>+7.2f}%")

# Save
conn.execute("DROP TABLE IF EXISTS pool_backtest_results")
conn.execute("""CREATE TABLE pool_backtest_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant TEXT UNIQUE, bets INTEGER, wins INTEGER, losses INTEGER,
    win_rate REAL, roi_pct REAL
)""")
for r in results:
    conn.execute("INSERT OR IGNORE INTO pool_backtest_results VALUES (NULL,?,?,?,?,?,?)", r)
conn.commit()
conn.close()
print(f"\n✅ Saved to pool_backtest_results table.")
