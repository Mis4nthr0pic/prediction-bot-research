#!/usr/bin/env python3
"""Fetch 3000 rounds sequentially, run strategies, save to DB."""
import sys, time, sqlite3
from pathlib import Path
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

RPC = "https://bsc-dataseed1.binance.org/"
CONTRACT = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
DB_PATH = Path.home() / "pancake_bot" / "pancake_bot.db"
DEPTH = 3000

ABI = [
    {"constant": True, "inputs": [], "name": "currentEpoch", "outputs": [{"name": "", "type": "uint256"}], "type": "function"},
    {"constant": True, "inputs": [{"name": "epoch", "type": "uint256"}], "name": "rounds", "outputs": [
        {"name": "epoch", "type": "uint256"}, {"name": "startTimestamp", "type": "uint256"},
        {"name": "lockTimestamp", "type": "uint256"}, {"name": "closeTimestamp", "type": "uint256"},
        {"name": "lockPrice", "type": "int256"}, {"name": "closePrice", "type": "int256"},
        {"name": "lockOracleId", "type": "uint256"}, {"name": "closeOracleId", "type": "uint256"},
        {"name": "totalAmount", "type": "uint256"}, {"name": "bullAmount", "type": "uint256"},
        {"name": "bearAmount", "type": "uint256"}, {"name": "rewardBaseCalAmount", "type": "uint256"},
        {"name": "rewardAmount", "type": "uint256"}, {"name": "oracleCalled", "type": "bool"}
    ], "type": "function"},
]

conn = sqlite3.connect(str(DB_PATH))
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("""CREATE TABLE IF NOT EXISTS backtest_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    epoch INTEGER NOT NULL, strategy TEXT NOT NULL, direction TEXT NOT NULL,
    confidence REAL, lock_price REAL, close_price REAL, result TEXT,
    change_pct REAL, created_at REAL NOT NULL, UNIQUE(epoch, strategy))""")

w3 = Web3(Web3.HTTPProvider(RPC))
w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
contract = w3.eth.contract(address=Web3.to_checksum_address(CONTRACT), abi=ABI)

cur_epoch = contract.functions.currentEpoch().call()
start_ep = cur_epoch - DEPTH - 10

print(f"Starting: epoch {start_ep} → {cur_epoch-1} ({DEPTH} rounds)")

# Check existing
existing = set()
for row in conn.execute("SELECT epoch FROM backtest_log WHERE strategy='mean_reversion'"):
    existing.add(row[0])
print(f"Already have {len(existing)} mean_reversion predictions")

rounds = []
fetch_start = time.time()
for i, ep in enumerate(range(start_ep, cur_epoch)):
    if ep in existing:
        continue
    for attempt in range(3):
        try:
            r = contract.functions.rounds(ep).call()
            rounds.append({
                "epoch": ep, "lock_price": r[4] / 1e8, "close_price": r[5] / 1e8,
                "bull": r[9] / 1e18, "bear": r[10] / 1e18, "oracle_called": bool(r[13]),
            })
            break
        except Exception:
            if attempt < 2:
                time.sleep(1)
    if i % 100 == 0:
        elapsed = time.time() - fetch_start
        rate = (i + 1) / elapsed if elapsed > 0 else 0
        print(f"  Fetched {i}/{DEPTH} ({rate:.0f}/s)...")

print(f"Fetched {len(rounds)} rounds in {time.time()-fetch_start:.0f}s")

# Run strategies
print("Simulating...")
ts = time.time()
streak_len = 4

for idx in range(len(rounds)):
    cur = rounds[idx]
    if not cur or not cur.get("oracle_called") or cur.get("close_price", 0) <= 0:
        continue
    
    lock, close = cur["lock_price"], cur["close_price"]
    actual = "UP" if close > lock else "DOWN" if close < lock else "TIE"
    if actual == "TIE":
        continue

    # ── Streak reversal ──
    if idx >= streak_len:
        outcomes = [rds["close_price"] > rds["lock_price"] for rds in rounds[idx-streak_len:idx]]
        if len(set(outcomes)) == 1:
            direction = "DOWN" if outcomes[0] else "UP"
            result = "won" if direction == actual else "lost"
            conn.execute("INSERT OR IGNORE INTO backtest_log (epoch,strategy,direction,confidence,lock_price,close_price,result,change_pct,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (cur["epoch"], "streak_reversal", direction, 0.70, lock, close, result, 0.0, ts))

    # ── Mean reversion ──
    if idx >= 1:
        prev = rounds[idx-1]
        if prev and prev.get("lock_price", 0) > 0:
            change = (prev["close_price"] - prev["lock_price"]) / prev["lock_price"] * 100
            if abs(change) >= 0.3:
                direction = "DOWN" if change > 0 else "UP"
                conf = min(0.50 + abs(change) * 0.5, 0.90)
                result = "won" if direction == actual else "lost"
                conn.execute("INSERT OR IGNORE INTO backtest_log (epoch,strategy,direction,confidence,lock_price,close_price,result,change_pct,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                             (cur["epoch"], "mean_reversion", direction, round(conf, 2), lock, close, result, round(change, 2), ts))

    # ── Momentum ──
    if idx >= 4:
        prices = [rds["close_price"] for rds in rounds[idx-4:idx] if rds and rds.get("close_price")]
        if len(prices) >= 2:
            change = (prices[-1] - prices[0]) / prices[0] * 100
            if abs(change) >= 0.05:
                direction = "UP" if change > 0 else "DOWN"
                conf = min(0.50 + abs(change) * 2, 0.95)
                result = "won" if direction == actual else "lost"
                conn.execute("INSERT OR IGNORE INTO backtest_log (epoch,strategy,direction,confidence,lock_price,close_price,result,change_pct,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                             (cur["epoch"], "momentum", direction, round(conf, 2), lock, close, result, round(change, 2), ts))

    if idx % 500 == 0:
        conn.commit()
        print(f"  Simulated {idx}/{len(rounds)}...")

conn.commit()

# Results
print(f"\n{'='*55}")
for sname in ["streak_reversal", "mean_reversion", "momentum"]:
    row = conn.execute("SELECT COUNT(*), SUM(CASE WHEN result='won' THEN 1 ELSE 0 END), SUM(CASE WHEN result='lost' THEN 1 ELSE 0 END) FROM backtest_log WHERE strategy=?", (sname,)).fetchone()
    total, wins, losses = row[0], row[1] or 0, row[2] or 0
    wr = wins / total * 100 if total else 0
    roi = (wins * 1.95 - total) / total * 100 if total else 0
    print(f"  {sname:<20s} bets={total:>4d} wins={wins:>4d} losses={losses:>4d} win%={wr:>5.1f}% roi/bet={roi:>+6.2f}%")

conn.close()
print("\n✅ Done")
