#!/usr/bin/env python3
"""Proper gate test with variable threshold and N values."""
import sqlite3

DB = "/Users/mis4nthr0pic/pancake_bot/pancake_bot.db"
conn = sqlite3.connect(DB)

rounds = []
for row in conn.execute("SELECT epoch, outcome FROM rounds_cache WHERE outcome IS NOT NULL AND outcome != 'TIE' ORDER BY epoch"):
    rounds.append({'epoch': row[0], 'outcome': row[1]})

def test_n(n, use_gate=False, gate_threshold=0.7, max_consec_losses=2):
    bets = 0; wins = 0
    streak_dir = None
    streak_len = 0
    last_bet_idx = -999
    consecutive_losses_same_dir = 0
    last_bet_dir = None
    blocked = 0
    
    for idx, r in enumerate(rounds):
        outcome = r['outcome']
        
        if outcome == streak_dir:
            streak_len += 1
        else:
            streak_dir = outcome
            streak_len = 1
            consecutive_losses_same_dir = 0
        
        since_last = idx - last_bet_idx
        if streak_len >= n and since_last >= n:
            pred = 'DOWN' if streak_dir == 'UP' else 'UP'
            
            gate_blocked = False
            if use_gate:
                recent = rounds[max(0, idx-10):idx]
                up_count = sum(1 for x in recent if x['outcome'] == 'UP')
                down_count = sum(1 for x in recent if x['outcome'] == 'DOWN')
                total = up_count + down_count
                
                if total >= 6:
                    ratio = max(up_count, down_count) / total
                    if ratio >= gate_threshold:
                        gate_blocked = True
                
                if not gate_blocked and consecutive_losses_same_dir >= max_consec_losses and last_bet_dir == pred:
                    gate_blocked = True
            
            if gate_blocked:
                blocked += 1
                continue
            
            look = idx + 1
            while look < len(rounds):
                look_r = rounds[look]
                bets += 1
                if pred == look_r['outcome']:
                    wins += 1
                    consecutive_losses_same_dir = 0
                else:
                    if pred == last_bet_dir:
                        consecutive_losses_same_dir += 1
                    else:
                        consecutive_losses_same_dir = 1
                    last_bet_dir = pred
                last_bet_idx = idx
                break
            look += 1
    
    wr = wins/bets*100 if bets else 0
    roi = (wins*1.95 - bets)/bets*100 if bets else 0
    return bets, wins, wr, roi, blocked

# Best combos
print(f"{'='*65}")
print(f"  GATE THRESHOLD SWEEP — sorted by ROI")
print(f"{'='*65}")
print(f"  {'Variant':<20s} {'Bets':>5s} {'Wins':>4s} {'WR':>6s} {'ROI':>8s} {'Blocked':>7s}")
print(f"  {'─'*52}")

all_results = []
for n in [2, 3, 4]:
    for threshold in [0.6, 0.65, 0.7, 0.75, 0.8]:
        for maxloss in [1, 2, 3]:
            name = f"N{n}_t{threshold:.0%}_l{maxloss}"
            bets, wins, wr, roi, blocked = test_n(n, use_gate=True, gate_threshold=threshold, max_consec_losses=maxloss)
            all_results.append((roi, name, bets, wins, wr, blocked))

for r in sorted(all_results, key=lambda x: x[0], reverse=True)[:15]:
    roi, name, bets, wins, wr, blocked = r
    print(f"  {name:<20s} {bets:>5d} {wins:>4d} {wr:>5.1f}% {roi:>+7.2f}% {blocked:>5d}")

print(f"\n{'='*65}")
print(f"  RAW (no gate) for comparison")
print(f"{'='*65}")
for n in [2, 3, 4]:
    bets, wins, wr, roi, _ = test_n(n, use_gate=False)
    print(f"  N{n} raw:              {bets:>5d} {wins:>4d} {wr:>5.1f}% {roi:>+7.2f}%")

conn.close()
