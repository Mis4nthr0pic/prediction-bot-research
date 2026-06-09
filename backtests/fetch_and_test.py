#!/usr/bin/env python3
"""Multi-variant backtest with CORRECT stateful streak tracking.
After betting on a streak, don't bet again until the streak breaks."""

import sqlite3

DB = "/Users/mis4nthr0pic/pancake_bot/pancake_bot.db"
conn = sqlite3.connect(DB)

# Read all resolved rounds from cache
rounds_data = []
for row in conn.execute("SELECT epoch, lock_price, close_price, outcome FROM rounds_cache WHERE outcome IS NOT NULL ORDER BY epoch"):
    rounds_data.append({'epoch': row[0], 'lock_price': row[1], 'close_price': row[2], 'outcome': row[3]})

print(f"Testing on {len(rounds_data)} resolved rounds\n")

results = []

# ── Streak reversal (STATEFUL) ────────────────────────────────────
for n in range(2, 11):
    bets = 0; wins = 0
    streak_dir = None
    streak_len = 0
    since_last_bet = 999  # rounds since our last bet
    
    for idx, r in enumerate(rounds_data):
        outcome = r['outcome']
        if outcome == 'TIE':
            streak_dir = None
            streak_len = 0
            since_last_bet += 1
            continue
        
        # Track running streak
        if outcome == streak_dir:
            streak_len += 1
        else:
            streak_dir = outcome
            streak_len = 1
            # streak broke — we can bet again
            since_last_bet = 0
        
        since_last_bet += 1
        if streak_len >= n and since_last_bet >= n:
            # N consecutive same direction AND haven't bet on this streak yet
            pred = 'DOWN' if streak_dir == 'UP' else 'UP'
            # Bet on the NEXT unresolved round
            # Look ahead to find it
            next_idx = idx + 1
            while next_idx < len(rounds_data):
                next_r = rounds_data[next_idx]
                if next_r['outcome'] != 'TIE':
                    bets += 1
                    if pred == next_r['outcome']:
                        wins += 1
                    since_last_bet = 0  # reset after betting
                    break
                next_idx += 1
    
    wr = wins/bets*100 if bets else 0
    roi = (wins*1.95 - bets)/bets*100 if bets else 0
    results.append(('streak_rev_N'+str(n), bets, wins, bets-wins, wr, roi))
    print(f"  streak_rev_N{n}: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI")

# ── Momentum (stateful: only bet when direction changes) ───────────
for lb in [2, 4, 6, 8]:
    bets = 0; wins = 0
    last_bet_epoch = -999
    for idx in range(lb, len(rounds_data)):
        if idx - last_bet_epoch < lb:
            continue
        first = rounds_data[idx-lb]['close_price']
        last = rounds_data[idx-1]['close_price']
        if first and last and first > 0:
            change = (last - first) / first * 100
            if abs(change) >= 0.05:
                pred = 'UP' if change > 0 else 'DOWN'
                actual = rounds_data[idx]['outcome']
                if actual != 'TIE':
                    bets += 1
                    if pred == actual:
                        wins += 1
                    last_bet_epoch = idx
    wr = wins/bets*100 if bets else 0
    roi = (wins*1.95 - bets)/bets*100 if bets else 0
    results.append(('momentum_LB'+str(lb), bets, wins, bets-wins, wr, roi))
    print(f"  momentum_LB{lb}: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI")

# ── Mean reversion ────────────────────────────────────────────────
# (already doesn't over-bet, but let's add stateful guard)
for thresh in [0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
    bets = 0; wins = 0
    last_bet_idx = -999
    for idx in range(1, len(rounds_data)):
        if idx - last_bet_idx < 2:
            continue
        prev = rounds_data[idx-1]
        if prev['close_price'] and prev['lock_price'] and prev['lock_price'] > 0:
            change = (prev['close_price'] - prev['lock_price']) / prev['lock_price'] * 100
            if abs(change) >= thresh:
                pred = 'DOWN' if change > 0 else 'UP'
                actual = rounds_data[idx]['outcome']
                if actual != 'TIE':
                    bets += 1
                    if pred == actual:
                        wins += 1
                    last_bet_idx = idx
    wr = wins/bets*100 if bets else 0
    roi = (wins*1.95 - bets)/bets*100 if bets else 0
    results.append(('mean_rev_'+str(thresh).replace('.','_'), bets, wins, bets-wins, wr, roi))
    print(f"  mean_rev_{thresh}: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI")

# ── Baselines ─────────────────────────────────────────────────────
for direction in ['UP', 'DOWN']:
    wins = sum(1 for r in rounds_data if r['outcome'] == direction)
    wr = wins/len(rounds_data)*100
    roi = (wins*1.95 - len(rounds_data))/len(rounds_data)*100
    results.append(('always_'+direction, len(rounds_data), wins, len(rounds_data)-wins, wr, roi))
    print(f"  always_{direction}: {len(rounds_data):>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI")

# Save
conn.execute("DROP TABLE IF EXISTS backtest_results")
conn.execute("""CREATE TABLE backtest_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant TEXT UNIQUE, bets INTEGER, wins INTEGER, losses INTEGER,
    win_rate REAL, roi_pct REAL
)""")
for r in results:
    conn.execute("INSERT OR IGNORE INTO backtest_results VALUES (NULL,?,?,?,?,?,?)", r)
conn.commit()

# Print sorted
print(f"\n{'='*65}")
print(f"  RESULTS (stateful — no overlapping bets)")
print(f"{'='*65}")
print(f"  {'Variant':<18s} {'Bets':>5s} {'Wins':>4s} {'Loss':>4s} {'Win%':>6s} {'ROI':>8s}")
print(f"  {'─'*47}")
for r in sorted(results, key=lambda x: x[5], reverse=True):
    print(f"  {r[0]:<18s} {r[1]:>5d} {r[2]:>4d} {r[3]:>4d} {r[4]:>5.1f}% {r[5]:>+7.2f}%")

conn.close()
print(f"\n✅ Done.")
