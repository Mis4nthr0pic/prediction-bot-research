"""Analyze streak_reversal payout multipliers at N=3 and N=4 over 1950 rounds."""
import sys, time, random
from concurrent.futures import ThreadPoolExecutor, as_completed
from execution import PredictionExecutor

ex = PredictionExecutor(dry_run=False)
current = ex.get_current_epoch()
start = max(current - 1950, 0)
total = current - start
print(f"Fetching {total} rounds ({start} -> {current - 1}) with 30 workers...", flush=True)

round_cache = {}
with ThreadPoolExecutor(max_workers=8) as pool:
    def fetch(ep):
        time.sleep(random.uniform(0.12, 0.2))
        return ep, ex.get_round(ep)
    fut_map = {pool.submit(fetch, ep): ep for ep in range(start, current)}
    done = 0
    for fut in as_completed(fut_map):
        ep = fut_map[fut]
        done += 1
        if done % 200 == 0:
            print(f"  {done}/{total} rounds fetched...", flush=True)
        try:
            _, result = fut.result()
            round_cache[ep] = result or {}
        except Exception:
            round_cache[ep] = {}

print(f"Got {len(round_cache)} rounds", flush=True)

rounds = []
for ep in sorted(round_cache):
    rd = round_cache[ep]
    lock = rd.get("lockPrice", 0) / 1e8
    close = rd.get("closePrice", 0) / 1e8
    oracle = rd.get("oracleCalled", False)
    bull = rd.get("bullAmount", 0) / 1e18
    bear = rd.get("bearAmount", 0) / 1e18
    total = rd.get("totalAmount", 0) / 1e18
    rounds.append({
        "epoch": ep,
        "lock": lock,
        "close": close,
        "oracle": oracle,
        "bull": bull,
        "bear": bear,
        "total": total,
    })

print(f"Got {len(rounds)} rounds", flush=True)

# Determine winning direction for each resolved round
for r in rounds:
    if r["close"] > 0 and r["lock"] > 0 and r["oracle"]:
        r["winner"] = "UP" if r["close"] > r["lock"] else "DOWN"

resolved = len([r for r in rounds if "winner" in r])
print(f"Resolved: {resolved}", flush=True)

# == ANALYZE MULTIPLIER DISTRIBUTION ==
# First, what do multipliers actually look like in the data?
all_mults = []
for r in rounds:
    if "winner" not in r:
        continue
    if r["bull"] > 0 and r["total"] > 0:
        up_mult = (r["total"] * 0.97) / r["bull"]
        down_mult = (r["total"] * 0.97) / r["bear"] if r["bear"] > 0 else 0
        all_mults.append({"epoch": r["epoch"], "up_mult": up_mult, "down_mult": down_mult})

if all_mults:
    avg_up = sum(m["up_mult"] for m in all_mults) / len(all_mults)
    avg_down = sum(m["down_mult"] for m in all_mults) / len(all_mults) if all_mults else 0
    print(f"\n--- OVERALL PAYOUT STATS ---")
    print(f"  Avg UP mult:   {avg_up:.4f}x (pool {sum(r['total'] for r in rounds if 'winner' in r)/len([r for r in rounds if 'winner' in r]):.4f} BNB avg)")
    print(f"  Avg DOWN mult: {avg_down:.4f}x" if avg_down else "  No DOWN data")

# Test streak_reversal at N=3, 4, 5, 6
for n in [3, 4, 5, 6]:
    bets = []
    for i in range(n, len(rounds)):
        r = rounds[i]
        if "winner" not in r:
            continue
        prev = rounds[i-n:i]
        if all("winner" in p for p in prev):
            dirs = [p["winner"] for p in prev]
            if len(set(dirs)) == 1:
                bet_dir = "DOWN" if dirs[0] == "UP" else "UP"
                won = r["winner"] == bet_dir
                
                # Actual payout multiplier
                if won:
                    win_side_pool = r["bull"] if bet_dir == "UP" else r["bear"]
                    if win_side_pool > 0 and r["total"] > 0:
                        mult = (r["total"] * 0.97) / win_side_pool
                    else:
                        mult = 1.94
                else:
                    mult = 0
                
                bets.append({
                    "epoch": r["epoch"],
                    "bet_dir": bet_dir,
                    "won": won,
                    "mult": round(mult, 4),
                    "total_pool": r["total"],
                    "bull": r["bull"],
                    "bear": r["bear"],
                })
    
    wins = [b for b in bets if b["won"]]
    losses = [b for b in bets if not b["won"]]
    
    if not bets:
        print(f"\n  N={n}: No bets triggered")
        continue
    
    avg_mult = sum(b["mult"] for b in wins) / len(wins) if wins else 0
    avg_pool = sum(b["total_pool"] for b in bets) / len(bets)
    avg_win_pool = sum(b["total_pool"] for b in wins) / len(wins) if wins else 0
    avg_loss_pool = sum(b["total_pool"] for b in losses) / len(losses) if losses else 0
    
    # Direction breakdown
    up_bets = [b for b in bets if b["bet_dir"] == "UP"]
    down_bets = [b for b in bets if b["bet_dir"] == "DOWN"]
    
    print(f"\n{'='*60}")
    print(f"  STREAK_REVERSAL N={n}")
    print(f"{'='*60}")
    print(f"  Total bets:     {len(bets)}")
    print(f"  UP bets:        {len(up_bets)} ({len([b for b in up_bets if b['won']])}W / {len([b for b in up_bets if not b['won']])}L)")
    print(f"  DOWN bets:      {len(down_bets)} ({len([b for b in down_bets if b['won']])}W / {len([b for b in down_bets if not b['won']])}L)")
    print(f"  Wins:           {len(wins)} ({len(wins)/len(bets)*100:.1f}%)")
    print(f"  Losses:         {len(losses)}")
    print(f"  Avg pool:       {avg_pool:.4f} BNB")
    print(f"  Avg win pool:   {avg_win_pool:.4f} BNB")
    print(f"  Avg loss pool:  {avg_loss_pool:.4f} BNB")
    print(f"  Avg payout:     {avg_mult:.4f}x")
    
    # Net P&L per 0.01 BNB bet
    net = sum(b["mult"] - 1 if b["won"] else -1 for b in bets)
    print(f"  Net P&L 0.01:   {net:.4f} BNB (${net*599:.2f})")
    print(f"  Net per bet:    {net/len(bets):+.4f} BNB")
    print(f"  ROI per bet:    {net/len(bets)*100:+.2f}%")
    
    # Min/Max multipliers for wins
    if wins:
        all_mults_here = [b["mult"] for b in wins]
        print(f"  Min win mult:   {min(all_mults_here):.4f}x")
        print(f"  Max win mult:   {max(all_mults_here):.4f}x")
        print(f"  Median win mult:{sorted(all_mults_here)[len(all_mults_here)//2]:.4f}x")
    
    # Breakeven analysis
    need = len(bets) / (2 * 0.97)  # approx break even wins needed
    print(f"  Breakeven WR:   {need/len(bets)*100:.1f}%")

print("\nDone.")
