#!/usr/bin/env python3
"""Massive backtest: fetch 3000 rounds, run all strategies, save to DB."""
import sys, time, json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

# ── Config ──────────────────────────────────────────────────────────
RPC = "https://bsc-dataseed1.binance.org/"
CONTRACT = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
DB_PATH = Path.home() / "pancake_bot" / "pancake_bot.db"
DEPTH = 3000
WORKERS = 8  # BSC RPC rate-limits hard — keep low
RETRY_DELAY = 2  # seconds between retries on failure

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

# ── DB helpers ──────────────────────────────────────────────────────
def init_db():
    import sqlite3
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("""CREATE TABLE IF NOT EXISTS backtest_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        epoch INTEGER NOT NULL,
        strategy TEXT NOT NULL,
        direction TEXT NOT NULL,
        confidence REAL,
        lock_price REAL,
        close_price REAL,
        result TEXT,
        change_pct REAL,
        created_at REAL NOT NULL,
        UNIQUE(epoch, strategy)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS rounds_cache (
        epoch INTEGER PRIMARY KEY,
        lock_price REAL,
        close_price REAL,
        bull_amount REAL,
        bear_amount REAL,
        total_amount REAL,
        oracle_called INTEGER
    )""")
    conn.commit()
    return conn

def save_pred(conn, epoch, strategy, direction, confidence, lock_px, close_px, result, change_pct, ts):
    try:
        conn.execute("""INSERT OR IGNORE INTO backtest_log
            (epoch, strategy, direction, confidence, lock_price, close_price, result, change_pct, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (epoch, strategy, direction, confidence, lock_px, close_px, result, change_pct, ts))
        conn.commit()
    except Exception:
        pass

def count_resolved(conn, strategy):
    row = conn.execute("SELECT COUNT(*) FROM backtest_log WHERE strategy=? AND result IS NOT NULL", (strategy,)).fetchone()
    return row[0] if row else 0

def win_rate(conn, strategy):
    row = conn.execute("SELECT COUNT(*), SUM(CASE WHEN result='won' THEN 1 ELSE 0 END) FROM backtest_log WHERE strategy=? AND result IS NOT NULL", (strategy,)).fetchone()
    if row and row[0]:
        return row[1] / row[0]
    return 0.0

# ── Fetch rounds ────────────────────────────────────────────────────
def fetch_round_batch(w3, contract, epochs):
    results = {}
    for ep in epochs:
        for attempt in range(3):
            try:
                r = contract.functions.rounds(ep).call()
                results[ep] = {
                    "lock_price": r[4] / 1e8,
                    "close_price": r[5] / 1e8,
                    "bull": r[9] / 1e18,
                    "bear": r[10] / 1e18,
                    "oracle_called": bool(r[13]),
                    "total": r[8] / 1e18,
                }
                break
            except Exception:
                if attempt < 2:
                    time.sleep(RETRY_DELAY)
                else:
                    results[ep] = None
    return results

# ── Strategies ──────────────────────────────────────────────────────
def streak_reversal(rounds_list, idx, length=4):
    """Bet opposite after N same-side outcomes."""
    if idx < length:
        return None
    outcomes = []
    for i in range(idx - length, idx):
        r = rounds_list[i]
        if not r or r.get("close_price") is None or r.get("lock_price") is None:
            return None
        if r["close_price"] > r["lock_price"]:
            outcomes.append("UP")
        elif r["close_price"] < r["lock_price"]:
            outcomes.append("DOWN")
        else:
            outcomes.append("TIE")

    if len(set(outcomes)) == 1 and outcomes[0] != "TIE":
        direction = "DOWN" if outcomes[0] == "UP" else "UP"
        return {"direction": direction, "confidence": 0.70, "strategy": "streak_reversal"}
    return None

def mean_reversion(rounds_list, idx, threshold_pct=0.3):
    """Bet reversal after a big move."""
    if idx < 1:
        return None
    r = rounds_list[idx - 1]
    if not r or r.get("close_price") is None or r.get("lock_price") is None:
        return None
    if r["lock_price"] == 0:
        return None

    change_pct = (r["close_price"] - r["lock_price"]) / r["lock_price"] * 100
    if abs(change_pct) >= threshold_pct:
        direction = "DOWN" if change_pct > 0 else "UP"
        conf = min(0.50 + abs(change_pct) * 0.5, 0.90)
        return {"direction": direction, "confidence": round(conf, 2), "change_pct": round(change_pct, 2), "strategy": "mean_reversion"}
    return None

def momentum(rounds_list, idx, lookback=4):
    """Bet direction of recent price trend."""
    if idx < lookback:
        return None
    prices = []
    for i in range(idx - lookback, idx):
        r = rounds_list[i]
        if not r or r.get("close_price") is None:
            return None
        prices.append(r["close_price"])
    if len(prices) < 2:
        return None
    change = (prices[-1] - prices[0]) / prices[0] * 100
    if abs(change) < 0.05:
        return None
    direction = "UP" if change > 0 else "DOWN"
    conf = min(0.50 + abs(change) * 2, 0.95)
    return {"direction": direction, "confidence": round(conf, 2), "change_pct": round(change, 2), "strategy": "momentum"}

# ── Simulate ────────────────────────────────────────────────────────
def simulate(rounds, strategies):
    """Run all strategies on resolved rounds, return predictions."""
    predictions = {fn.__name__: [] for fn in strategies}
    ts = time.time()
    for idx in range(1, len(rounds)):
        cur = rounds[idx]
        if not cur:
            continue
        if cur.get("close_price") is None or cur["close_price"] == 0:
            continue
        if not cur.get("oracle_called"):
            continue

        for fn in strategies:
            sig = fn(rounds, idx)
            if sig:
                result = None
                if cur["close_price"] > cur["lock_price"]:
                    actual = "UP"
                elif cur["close_price"] < cur["lock_price"]:
                    actual = "DOWN"
                else:
                    actual = "TIE"
                if actual != "TIE":
                    result = "won" if sig["direction"] == actual else "lost"
                predictions[fn.__name__].append({
                    "epoch": cur["epoch"],
                    "strategy": fn.__name__,
                    "direction": sig["direction"],
                    "confidence": sig["confidence"],
                    "lock_price": cur["lock_price"],
                    "close_price": cur["close_price"],
                    "result": result,
                    "change_pct": sig.get("change_pct", 0.0),
                    "created_at": ts,
                })
    return predictions

# ── Main ────────────────────────────────────────────────────────────
def main():
    print(f"\n  📡 Fetching last {DEPTH} rounds from BSC...")
    w3 = Web3(Web3.HTTPProvider(RPC))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

    cur_epoch = w3.eth.contract(address=Web3.to_checksum_address(CONTRACT), abi=ABI).functions.currentEpoch().call()
    start_epoch = cur_epoch - DEPTH - 10
    print(f"     Current epoch: {cur_epoch}")
    print(f"     Fetching {start_epoch} → {cur_epoch - 1} ({DEPTH} rounds)")

    # Check DB for existing backtest data first
    conn = init_db()
    existing_pairs = set()
    for row in conn.execute("SELECT DISTINCT epoch, strategy FROM backtest_log WHERE result IS NOT NULL"):
        existing_pairs.add((row[0], row[1]))
    print(f"     Already simulated: {len(existing_pairs)} predictions")

    # Check which rounds we already have cached
    cached_epochs = set()
    for row in conn.execute("SELECT epoch FROM rounds_cache"):
        cached_epochs.add(row[0])
    print(f"     Rounds cached: {len(cached_epochs)}")

    missing_epochs = []
    for ep in range(start_epoch, cur_epoch):
        if (ep, "streak_reversal") in existing_pairs and (ep, "mean_reversion") in existing_pairs and (ep, "momentum") in existing_pairs:
            continue
        missing_epochs.append(ep)

    # Only fetch epochs not already in rounds_cache
    to_fetch = [ep for ep in missing_epochs if ep not in cached_epochs]
    print(f"     Need to fetch from chain: {len(to_fetch)} rounds")

    all_rounds = {}
    if to_fetch:
        print(f"     Fetching {len(to_fetch)} rounds from BSC...")
        w3 = Web3(Web3.HTTPProvider(RPC))
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        contract = w3.eth.contract(address=Web3.to_checksum_address(CONTRACT), abi=ABI)
        batch_size = 50
        fetched = 0

        for i in range(0, len(to_fetch), batch_size):
            batch = to_fetch[i:i+batch_size]
            for ep in batch:
        for ep in batch:
            for attempt in range(3):
                try:
                    r = contract.functions.rounds(ep).call()
                    all_rounds[ep] = {
                        "lock_price": r[4] / 1e8,
                        "close_price": r[5] / 1e8,
                        "bull": r[9] / 1e18,
                        "bear": r[10] / 1e18,
                        "oracle_called": bool(r[13]),
                        "total": r[8] / 1e18,
                        "epoch": ep,
                    }
                    break
                except Exception:
                    if attempt < 2:
                        time.sleep(RETRY_DELAY)
        fetched += len(batch)
        print(f"     Fetched {min(fetched, len(chunks))}/{len(chunks)} rounds...")

        # Save this batch to rounds_cache immediately
        for ep, rd in all_rounds.items():
            if ep in batch:
                conn.execute("""INSERT OR REPLACE INTO rounds_cache
                    (epoch, lock_price, close_price, bull_amount, bear_amount, total_amount, oracle_called)
                    VALUES (?,?,?,?,?,?,?)""",
                    (rd["epoch"], rd["lock_price"], rd["close_price"], rd["bull"], rd["bear"], rd["total"], int(rd["oracle_called"])))
        conn.commit()

    print(f"\n     Downloaded {len(all_rounds)} rounds.")
    print(f"     Ordered rounds into list...")

    # Build ordered round list
    ordered = []
    for ep in range(start_epoch, cur_epoch):
        if ep in all_rounds and all_rounds[ep]:
            r = all_rounds[ep]
            r["epoch"] = ep
            ordered.append(r)

    resolve_pct = sum(1 for r in ordered if r.get("oracle_called") and r.get("close_price", 0) > 0) / len(ordered) * 100
    print(f"     Resolved: {resolve_pct:.0f}%")

    strategies = [streak_reversal, mean_reversion, momentum]
    print(f"\n  🧪 Simulating strategies (saving incrementally)...")
    saved = 0
    ts = time.time()
    for idx in range(1, len(ordered)):
        cur = ordered[idx]
        if not cur:
            continue
        if cur.get("close_price") is None or cur["close_price"] == 0:
            continue
        if not cur.get("oracle_called"):
            continue

        for fn in strategies:
            sig = fn(ordered, idx)
            if sig:
                result = None
                if cur["close_price"] > cur["lock_price"]:
                    actual = "UP"
                elif cur["close_price"] < cur["lock_price"]:
                    actual = "DOWN"
                else:
                    actual = "TIE"
                if actual != "TIE":
                    result = "won" if sig["direction"] == actual else "lost"
                save_pred(conn, cur["epoch"], fn.__name__, sig["direction"], sig["confidence"],
                          cur["lock_price"], cur["close_price"], result, sig.get("change_pct", 0.0), ts)
                saved += 1

        # Commit every 50 rounds so partial progress is never lost
        if saved > 0 and saved % 50 == 0:
            conn.commit()
            print(f"     ...saved {saved} predictions so far")
    conn.commit()
    print(f"     Saved {saved} new predictions.")

    # Results
    print(f"\n  📊 BACKTEST RESULTS ({DEPTH} rounds, {len(ordered)} fetched)")
    print(f"  {'='*55}")
    headers = f"  {'Strategy':<20s} {'Bets':>6s} {'Wins':>5s} {'Loss':>5s} {'Win%':>7s} {'ROI/bet':>9s}"
    print(headers)
    print(f"  {'─'*55}")

    for sname in ["streak_reversal", "mean_reversion", "momentum"]:
        total = count_resolved(conn, sname)
        wr = win_rate(conn, sname)
        if total > 0:
            wins_row = conn.execute("SELECT COUNT(*) FROM backtest_log WHERE strategy=? AND result='won'", (sname,)).fetchone()
            losses_row = conn.execute("SELECT COUNT(*) FROM backtest_log WHERE strategy=? AND result='lost'", (sname,)).fetchone()
            wins = wins_row[0] if wins_row else 0
            losses = losses_row[0] if losses_row else 0
            # ROI/bet uses avg payout 1.95x (after fee) for wins
            roi = (wins * 1.95 - total) / total * 100 if total else 0
            print(f"  {sname:<20s} {total:>6d} {wins:>5d} {losses:>5d} {wr*100:>6.1f}% {roi:>+7.2f}%")

    conn.close()
    print(f"\n  ✅ Done. Data saved to backtest_log table.\n")

if __name__ == "__main__":
    main()
