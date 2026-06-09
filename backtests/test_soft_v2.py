#!/usr/bin/env python3
import sqlite3

DB = "/Users/mis4nthr0pic/pancake_bot/pancake_bot.db"
conn = sqlite3.connect(DB)

rounds_data = []
for row in conn.execute("SELECT epoch, outcome FROM rounds_cache WHERE outcome IS NOT NULL ORDER BY epoch"):
    rounds_data.append({'epoch': row[0], 'outcome': row[1]})

print(f"Testing on {len(rounds_data)} resolved rounds\n")

# N2 + Soft Protection v2
bets = 0; wins = 0
streak_dir = None
streak_len = 0
since_last_bet = 999
consec_losses = 0
losses_same_side = 0
last_bet_side = None
cooldown_remaining = 0
side_cooldown = {'UP': 0, 'DOWN': 0}

for idx, r in enumerate(rounds_data):
    outcome = r['outcome']
    if outcome == 'TIE':
        streak_dir = None; streak_len = 0; since_last_bet += 1
        if cooldown_remaining > 0: cooldown_remaining -= 1
        for k in side_cooldown:
            if side_cooldown[k] > 0: side_cooldown[k] -= 1
        continue

    if outcome == streak_dir:
        streak_len += 1
    else:
        streak_dir = outcome
        streak_len = 1
        since_last_bet = 0

    since_last_bet += 1
    if cooldown_remaining > 0: cooldown_remaining -= 1
    for k in side_cooldown:
        if side_cooldown[k] > 0: side_cooldown[k] -= 1

    if streak_len < 2: continue
    if since_last_bet < 2: continue
    if cooldown_remaining > 0: continue

    pred = 'DOWN' if streak_dir == 'UP' else 'UP'
    if side_cooldown[pred] > 0: continue

    next_idx = idx + 1
    while next_idx < len(rounds_data):
        next_r = rounds_data[next_idx]
        if next_r['outcome'] != 'TIE':
            bets += 1
            if pred == next_r['outcome']:
                wins += 1
                consec_losses = 0
                losses_same_side = 0
                last_bet_side = None
            else:
                consec_losses += 1
                if pred == last_bet_side:
                    losses_same_side += 1
                else:
                    losses_same_side = 1
                last_bet_side = pred
                if consec_losses >= 4:
                    cooldown_remaining = 3
                elif losses_same_side >= 2:
                    side_cooldown[pred] = 3
                elif consec_losses >= 2:
                    cooldown_remaining = 1
            since_last_bet = 0
            break
        next_idx += 1

wr = wins/bets*100 if bets else 0
roi = (wins*1.95 - bets)/bets*100 if bets else 0
avg_daily = bets / 10.4

print(f"  N2 Soft v2: {bets:>5d} bets, {wins:>4d} wins, {wr:>5.1f}% WR, {roi:>+7.2f}% ROI")
print(f"  Daily bets:    {avg_daily:.0f}")
print(f"  Daily profit:  ${avg_daily*0.002*roi/100*598:.2f}")
print(f"  Raw N2:        765 bets, 53.6% WR, +4.44% ROI, $3.94/day")
conn.close()
