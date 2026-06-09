"""Silent fetch + analyze for N=3 and N=4 streak reversal payouts."""
import sys, time, json
from concurrent.futures import ThreadPoolExecutor, as_completed
from web3 import Web3

# Direct web3 — no verbose logging from execution.py
w3 = Web3(Web3.HTTPProvider("https://bsc-dataseed.binance.org"))
abi = json.loads('[{"inputs":[{"internalType":"uint256","name":"","type":"uint256"}],"name":"rounds","outputs":[{"internalType":"uint256","name":"epoch","type":"uint256"},{"internalType":"uint256","name":"startTimestamp","type":"uint256"},{"internalType":"uint256","name":"lockTimestamp","type":"uint256"},{"internalType":"uint256","name":"closeTimestamp","type":"uint256"},{"internalType":"int256","name":"lockPrice","type":"int256"},{"internalType":"int256","name":"closePrice","type":"int256"},{"internalType":"uint256","name":"lockOracleId","type":"uint256"},{"internalType":"uint256","name":"closeOracleId","type":"uint256"},{"internalType":"uint256","name":"totalAmount","type":"uint256"},{"internalType":"uint256","name":"bullAmount","type":"uint256"},{"internalType":"uint256","name":"bearAmount","type":"uint256"},{"internalType":"uint256","name":"rewardBaseCalAmount","type":"uint256"},{"internalType":"uint256","name":"rewardAmount","type":"uint256"},{"internalType":"bool","name":"oracleCalled","type":"bool"}],"stateMutability":"view","type":"function"},{"inputs":[],"name":"currentEpoch","outputs":[{"internalType":"uint256","name":"","type":"uint256"}],"stateMutability":"view","type":"function"}]')
contract = w3.eth.contract(address="0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA", abi=abi)

current = contract.functions.currentEpoch().call()
start = max(current - 1950, 0)
total = current - start
print(f"Fetching {total} rounds ({start} -> {current-1})...", flush=True)

round_cache = {}
with ThreadPoolExecutor(max_workers=15) as pool:
    def fetch(ep):
        time.sleep(0.08)
        try:
            return ep, contract.functions.rounds(ep).call()
        except Exception as e:
            return ep, None
    fut_map = {pool.submit(fetch, ep): ep for ep in range(start, current)}
    for i, fut in enumerate(as_completed(fut_map), 1):
        ep = fut_map[fut]
        if i % 400 == 0:
            print(f"  {i}/{total}", flush=True)
        try:
            round_cache[ep] = fut.result()[1]
        except:
            round_cache[ep] = None

print(f"Got {len(round_cache)} rounds, processing...", flush=True)

rounds = []
for ep in sorted(round_cache):
    rd = round_cache[ep]
    if rd is None:
        continue
    lock_raw = rd[4]
    close_raw = rd[5]
    oracle = rd[13]
    if lock_raw <= 0 or close_raw <= 0 or not oracle:
        continue
    lock = lock_raw / 1e8
    close = close_raw / 1e8
    rounds.append({
        "epoch": ep,
        "winner": "UP" if close > lock else "DOWN",
        "total": rd[8] / 1e18,
        "bull": rd[9] / 1e18,
        "bear": rd[10] / 1e18,
    })

print(f"Resolved: {len(rounds)} rounds", flush=True)

for n in [3, 4]:
    bets = []
    for i in range(n, len(rounds)):
        r = rounds[i]
        prev = rounds[i-n:i]
        dirs = [p["winner"] for p in prev]
        if len(set(dirs)) != 1:
            continue
        bet_dir = "DOWN" if dirs[0] == "UP" else "UP"
        won = r["winner"] == bet_dir
        if won:
            win_side = r["bull"] if bet_dir == "UP" else r["bear"]
            mult = (r["total"] * 0.97) / win_side if win_side > 0 and r["total"] > 0 else 1.94
        else:
            mult = 0
        bets.append({"won": won, "mult": round(mult, 4), "total": r["total"]})
    
    wins = [b for b in bets if b["won"]]
    losses = [b for b in bets if not b["won"]]
    if not bets:
        print(f"\nN={n}: no bets")
        continue
    
    all_mults = sorted([b["mult"] for b in wins]) if wins else []
    avg_mult = sum(all_mults)/len(all_mults) if all_mults else 0
    medal_mult = all_mults[len(all_mults)//2] if all_mults else 0
    below = sum(1 for m in all_mults if m < 1.94)
    
    print(f"\n=== STREAK_REVERSAL N={n} ({len(bets)} bets) ===")
    print(f"  Win rate: {len(wins)}/{len(bets)} ({len(wins)/len(bets)*100:.1f}%)")
    print(f"  Avg win mult: {avg_mult:.4f}x")
    print(f"  Median mult:  {medal_mult:.4f}x")
    print(f"  Mult range:   {all_mults[0]:.4f}x - {all_mults[-1]:.4f}x" if all_mults else "  No wins")
    print(f"  Wins <1.94x:  {below}/{len(wins)} ({below/len(wins)*100:.1f}%)")
    print(f"  Avg pool all: {sum(b['total'] for b in bets)/len(bets):.4f} BNB")
    
    if wins:
        wp = [b["total"] for b in wins]
        lp = [b["total"] for b in losses]
        print(f"  Avg pool win: {sum(wp)/len(wp):.4f} | loss: {sum(lp)/len(lp):.4f}")
    
    net = sum(b["mult"] - 1 if b["won"] else -1 for b in bets)
    print(f"  Net P&L 0.01: {net:.4f} BNB (${net*599:.2f})")
    print(f"  ROI/bet:      {net/len(bets)*100:+.2f}%")

print("\nDone.")
