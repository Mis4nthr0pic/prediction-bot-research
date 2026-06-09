#!/usr/bin/env python3
"""Multi-variant backtest: fetch rounds, test 20+ strategy configs, save ALL to DB."""
import time, sys
from pathlib import Path
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

RPC = "https://bsc-dataseed1.binance.org/"
CONTRACT = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
DB_PATH = Path.home() / "pancake_bot" / "pancake_bot.db"
DEPTH = 3000
RETRY = 2

ABI = [{"constant": True, "inputs": [], "name": "currentEpoch", "outputs": [{"name":"","type":"uint256"}], "type": "function"},
       {"constant": True, "inputs": [{"name":"epoch","type":"uint256"}], "name": "rounds", "outputs": [
           {"name":"epoch","type":"uint256"},{"name":"startTimestamp","type":"uint256"},{"name":"lockTimestamp","type":"uint256"},{"name":"closeTimestamp","type":"uint256"},{"name":"lockPrice","type":"int256"},{"name":"closePrice","type":"int256"},{"name":"lockOracleId","type":"uint256"},{"name":"closeOracleId","type":"uint256"},{"name":"totalAmount","type":"uint256"},{"name":"bullAmount","type":"uint256"},{"name":"bearAmount","type":"uint256"},{"name":"rewardBaseCalAmount","type":"uint256"},{"name":"rewardAmount","type":"uint256"},{"name":"oracleCalled","type":"bool"}
       ], "type": "function"}]

# ── DB ──
import sqlite3
def init_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("""CREATE TABLE IF NOT EXISTS rounds_cache (
        epoch INTEGER PRIMARY KEY, lock_price REAL, close_price REAL,
        bull_amount REAL, bear_amount REAL, total_amount REAL, oracle_called INTEGER)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS backtest_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        variant TEXT NOT NULL, epoch INTEGER NOT NULL,
        direction TEXT, result TEXT,
        UNIQUE(variant, epoch))""")
    conn.commit()
    return conn

def save_result(conn, variant, epoch, direction, result):
    try:
        conn.execute("INSERT OR IGNORE INTO backtest_results (variant, epoch, direction, result) VALUES (?,?,?,?)",
                     (variant, epoch, direction, result))
    except: pass

def make_label(params):
    """Generate concise label from params dict."""
    if params.get('strategy') == 'streak_reversal':
        return f"sr_N{params['N']}"
    elif params.get('strategy') == 'mean_reversion':
        return f"mr_{params['threshold']}pct"
    elif params.get('strategy') == 'momentum':
        return f"mom_{params['lookback']}"
    elif params.get('strategy') == 'always':
        return f"always_{params['direction']}"
    return params.get('strategy', 'unknown')

# ── Fetch rounds (sequential, saves to rounds_cache) ──
def fetch_missing(conn, w3, contract, start_ep, end_ep):
    cached = set(r[0] for r in conn.execute("SELECT epoch FROM rounds_cache"))
    missing = [ep for ep in range(start_ep, end_ep) if ep not in cached]
    if not missing:
        print(f"  All {end_ep - start_ep} rounds already cached.")
        return load_rounds(conn, start_ep, end_ep)

    print(f"  Fetching {len(missing)} missing rounds from chain...")
    batch = []
    for i, ep in enumerate(missing):
        for attempt in range(3):
            try:
                r = contract.functions.rounds(ep).call()
                conn.execute("""INSERT OR REPLACE INTO rounds_cache
                    (epoch, lock_price, close_price, bull_amount, bear_amount, total_amount, oracle_called)
                    VALUES (?,?,?,?,?,?,?)""",
                    (ep, r[4]/1e8, r[5]/1e8, r[9]/1e18, r[10]/1e18, r[8]/1e18, int(r[13])))
                batch.append(ep)
                break
            except: time.sleep(RETRY)
        if (i+1) % 100 == 0:
            conn.commit()
            print(f"    {i+1}/{len(missing)}")
    conn.commit()
    print(f"  Done. {len(missing)} fetched, {len(batch)} successful.")
    return load_rounds(conn, start_ep, end_ep)

def load_rounds(conn, start_ep, end_ep):
    """Load ordered list of resolved rounds from cache."""
    rows = conn.execute("""SELECT epoch, lock_price, close_price, oracle_called
        FROM rounds_cache WHERE epoch >= ? AND epoch < ? AND oracle_called = 1
        AND close_price > 0 ORDER BY epoch""", (start_ep, end_ep)).fetchall()
    return [{"epoch": r[0], "lock": r[1], "close": r[2], "oracle": bool(r[3])} for r in rows]

# ── Strategy implementations ──
def streak_reversal(rounds, idx, N):
    if idx < N: return None
    outcomes = []
    for i in range(idx - N, idx):
        r = rounds[i]
        if r["close"] > r["lock"]: outcomes.append("UP")
        elif r["close"] < r["lock"]: outcomes.append("DOWN")
        else: outcomes.append("TIE")
    if len(set(outcomes)) == 1 and outcomes[0] != "TIE":
        return "DOWN" if outcomes[0] == "UP" else "UP"
    return None

def mean_reversion(rounds, idx, threshold):
    if idx < 1: return None
    r = rounds[idx - 1]
    change = (r["close"] - r["lock"]) / r["lock"] * 100 if r["lock"] else 0
    if abs(change) >= threshold:
        return "DOWN" if change > 0 else "UP"
    return None

def momentum(rounds, idx, lookback):
    if idx < lookback: return None
    prices = [rounds[i]["close"] for i in range(idx - lookback, idx)]
    change = (prices[-1] - prices[0]) / prices[0] * 100
    if abs(change) < 0.05: return None
    return "UP" if change > 0 else "DOWN"

# ── Simulate one variant ──
def simulate(rounds, strategy_fn, **params):
    results = []
    resolved = 0
    for idx in range(1, len(rounds)):
        cur = rounds[idx]
        if not cur.get("oracle"): continue
        sig = strategy_fn(rounds, idx, **params)
        if sig:
            actual = "UP" if cur["close"] > cur["lock"] else ("DOWN" if cur["close"] < cur["lock"] else "TIE")
            if actual != "TIE":
                result = "won" if sig == actual else "lost"
                results.append({"epoch": cur["epoch"], "direction": sig, "result": result})
        if cur.get("oracle"):
            resolved += 1
    return results, resolved

# ── Main ──
def main():
    print(f"\n=== MULTI-VARIANT BACKTEST ===\n")
    conn = init_db()

    # Determine range
    w3 = Web3(Web3.HTTPProvider(RPC))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    contract = w3.eth.contract(address=Web3.to_checksum_address(CONTRACT), abi=ABI)
    cur_epoch = contract.functions.currentEpoch().call()
    start_ep = cur_epoch - DEPTH - 10
    print(f"Range: epoch {start_ep} → {cur_epoch-1} ({DEPTH} rounds)")
    print()

    # Fetch missing rounds
    rounds = fetch_missing(conn, w3, contract, start_ep, cur_epoch)
    print(f"Resolved rounds loaded: {len(rounds)}")
    print()

    # Define all variants
    variants = []
    # 1. Streak reversal: N=2 through N=10
    for n in range(2, 11):
        variants.append((f"sr_N{n}", streak_reversal, {"N": n}))
    # 2. Mean reversion: thresholds
    for t in [0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
        variants.append((f"mr_{t}pct", mean_reversion, {"threshold": t}))
    # 3. Momentum: lookbacks
    for lb in [2, 4, 6, 8]:
        variants.append((f"mom_{lb}", momentum, {"lookback": lb}))
    # 4. Baseline: always UP / always DOWN
    for d in ["UP", "DOWN"]:
        variants.append((f"always_{d}", lambda r, i, d=d: d, {}))
    # 5. Combined: streak_reversal with confidence threshold
    #    (just run sr_N with different N values already covered above)

    # Run all variants
    results = []
    for label, fn, params in variants:
        predictions, total_resolved = simulate(rounds, fn, **params)
        # Save to DB
        for p in predictions:
            save_result(conn, label, p["epoch"], p["direction"], p["result"])
        conn.commit()

        # Compute stats
        total = len(predictions)
        won = sum(1 for p in predictions if p["result"] == "won")
        lost = sum(1 for p in predictions if p["result"] == "lost")
        wr = won / total * 100 if total else 0
        roi = (won * 1.95 - total) / total * 100 if total else 0
        results.append((label, total, won, lost, wr, roi))
        print(f"  {label:<14s}  {total:>5d} bets  {won:>4d}W/{lost:<4d}L  {wr:>5.1f}% WR  {roi:>+6.2f}% ROI")

    # Summary sorted by ROI
    print(f"\n{'='*65}")
    print(f"  SORTED BY ROI")
    print(f"{'='*65}")
    print(f"  {'Variant':<14s} {'Bets':>6s}  {'W/L':>11s}  {'Win%':>6s}  {'ROI':>8s}")
    print(f"  {'─'*52}")
    for label, total, won, lost, wr, roi in sorted(results, key=lambda x: -x[5]):
        print(f"  {label:<14s} {total:>5d}  {won:>4d}/{lost:<4d}  {wr:>5.1f}%  {roi:>+6.2f}%")

    conn.close()
    print(f"\n✅ Done. Results saved to backtest_results table.\n")

if __name__ == "__main__":
    main()
