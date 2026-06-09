#!/usr/bin/env python3
"""Standalone streak_reversal backtest — no DB, no bot state, just chain data."""

import sys
import time
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

RPC = "https://bsc-dataseed.binance.org/"
CONTRACT = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"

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


def fetch_rounds(w3, contract, start, end, workers=20):
    """Fetch round data in parallel with progress."""
    rounds = {}
    total = end - start
    print(f"  Fetching {total} rounds ({start}→{end-1}) with {workers} workers...")
    start_t = time.time()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        fut_map = {pool.submit(contract.functions.rounds(ep).call): ep
                   for ep in range(start, end)}
        done = 0
        for fut in as_completed(fut_map):
            ep = fut_map[fut]
            try:
                rd = fut.result()
                rounds[ep] = {
                    "lockPrice": rd[4], "closePrice": rd[5],
                    "bullAmount": rd[9], "bearAmount": rd[10],
                    "totalAmount": rd[8], "oracleCalled": rd[13],
                }
            except Exception:
                rounds[ep] = None
            done += 1
            if done % 200 == 0:
                elapsed = time.time() - start_t
                rate = done / elapsed if elapsed > 0 else 0
                print(f"    {done}/{total} rounds ({rate:.0f}/s)...")

    elapsed = time.time() - start_t
    print(f"  Done in {elapsed:.0f}s ({total/elapsed:.0f} rounds/s)")
    return rounds


def resolve_round(rd):
    """Return 'UP', 'DOWN', 'TIE', or None (unresolved)."""
    if not rd or not rd.get("oracleCalled"):
        return None
    lock = rd["lockPrice"]
    close = rd["closePrice"]
    if lock == 0 or close == 0:
        return None
    if close > lock:
        return "UP"
    elif close < lock:
        return "DOWN"
    else:
        return "TIE"


def run_streak_reversal(rounds_by_epoch, streak_len=3, bet=0.01, payout=1.94):
    """Run streak_reversal on ordered rounds.
    
    When we see N consecutive same-direction outcomes, we bet the opposite on
    the *next* resolved round (not the one that completed the streak).
    """
    sorted_epochs = sorted(rounds_by_epoch.keys())
    outcomes = []  # list of (epoch, winning_direction)
    bets_log = []  # list of {epoch, direction, result, pnl}

    bankroll = 1.0
    peak = bankroll
    max_dd = 0
    consecutive_wins = 0
    consecutive_losses = 0
    max_win_streak = 0
    max_loss_streak = 0

    # Track pending signal: when we see N in a row, the NEXT resolved round
    # triggers a bet. pending_bet = ("UP" or "DOWN") or None
    pending_bet = None
    pending_reason = ""

    for ep in sorted_epochs:
        win_dir = resolve_round(rounds_by_epoch[ep])
        if win_dir is None or win_dir == "TIE":
            continue
        outcomes.append((ep, win_dir))

        # If we have a pending bet, this round resolves it
        if pending_bet:
            won = pending_bet == win_dir
            if won:
                pnl = bet * (payout - 1)
                bankroll += pnl
                consecutive_wins += 1
                consecutive_losses = 0
            else:
                pnl = -bet
                bankroll += pnl
                consecutive_losses += 1
                consecutive_wins = 0

            if bankroll > peak:
                peak = bankroll
            dd = (peak - bankroll) / peak * 100
            if dd > max_dd:
                max_dd = dd
            if consecutive_wins > max_win_streak:
                max_win_streak = consecutive_wins
            if consecutive_losses > max_loss_streak:
                max_loss_streak = consecutive_losses

            bets_log.append({
                "epoch": ep, "direction": pending_bet,
                "result": "WON" if won else "LOST",
                "pnl": round(pnl, 4), "bankroll": round(bankroll, 4),
            })
            pending_bet = None

        # Check for signal: last N all same direction?
        if len(outcomes) >= streak_len:
            last_n = [o[1] for o in outcomes[-streak_len:]]
            if len(set(last_n)) == 1:
                pending_bet = "DOWN" if last_n[0] == "UP" else "UP"

    return bets_log, max_dd, max_win_streak, max_loss_streak, outcomes


def main():
    print("=" * 60)
    print("  STREAK REVERSAL BACKTEST — BNB 5min Prediction Rounds")
    print("=" * 60)

    w3 = Web3(Web3.HTTPProvider(RPC))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    assert w3.is_connected(), "Cannot connect to BSC RPC"
    contract = w3.eth.contract(address=CONTRACT, abi=ABI)
    print(f"  ✅ Connected to BSC (block: {w3.eth.block_number})")

    current = contract.functions.currentEpoch().call()
    print(f"  Current epoch: {current}")
    start_ep = max(486000, current - 2000)
    print(f"  Fetching epochs {start_ep} → {current - 1} ({current - start_ep} rounds)")

    rounds_data = fetch_rounds(w3, contract, start_ep, current, workers=25)

    # Filter valid rounds
    resolved = {ep: rd for ep, rd in rounds_data.items()
                if rd and resolve_round(rd) not in (None, "TIE")}
    ties = sum(1 for rd in rounds_data.values()
               if rd and resolve_round(rd) == "TIE")
    unresolved = sum(1 for rd in rounds_data.values()
                     if rd is None or resolve_round(rd) is None)
    total_valid = len(rounds_data) - unresolved - ties
    print(f"\n  📊 Data summary:")
    print(f"      Total epochs:    {len(rounds_data)}")
    print(f"      Resolved:        {len(resolved)} ({len(resolved)/len(rounds_data)*100:.0f}%)")
    print(f"      Ties:            {ties}")
    print(f"      Unresolved/empty:{unresolved}")

    # Run backtest at multiple bet sizes
    bet_sizes = [0.001, 0.003, 0.01, 0.05]
    # Also test the current bankroll-scaled suggestion
    print(f"\n{'='*60}")
    print(f"  🎯 STREAK REVERSAL (N=3, payout=1.94x)")
    print(f"{'='*60}")

    results = {}
    for bet in bet_sizes:
        bets_log, max_dd, max_ws, max_ls, outcomes = run_streak_reversal(
            rounds_data, streak_len=3, bet=bet
        )
        total = len(bets_log)
        if total == 0:
            continue
        wins = sum(1 for b in bets_log if b["result"] == "WON")
        losses = total - wins
        net_pnl = sum(b["pnl"] for b in bets_log)
        win_rate = wins / total * 100

        start_bank = 1.0
        end_bank = bets_log[-1]["bankroll"] if bets_log else 1.0
        roi = (end_bank - start_bank) / start_bank * 100

        results[bet] = {
            "total": total, "wins": wins, "losses": losses,
            "win_rate": win_rate, "net_pnl": round(net_pnl, 4),
            "max_dd": round(max_dd, 2), "roi": round(roi, 2),
            "max_win_streak": max_ws, "max_loss_streak": max_ls,
            "end_bankroll": round(end_bank, 4),
        }

        print(f"\n  {'─'*56}")
        print(f"  Bet size: {bet} BNB")
        print(f"  {'─'*56}")
        print(f"    Total bets:       {total}")
        print(f"    Win rate:         {win_rate:.1f}% ({wins}W/{losses}L)")
        print(f"    Net P&L:          {net_pnl:+.4f} BNB")
        print(f"    ROI:              {roi:+.2f}%")
        print(f"    Max drawdown:     {max_dd:.2f}%")
        print(f"    Max win streak:   {max_ws}")
        print(f"    Max loss streak:  {max_ls}")
        cost_10los = max_ls * bet if max_ls >= 10 else 10 * bet
        print(f"    10-loss cost:     {cost_10los:.4f} BNB ({'✅' if cost_10los <= 0.0645 else '⚠️'})")

    # Calculate USD equivalents at ~$599/BNB
    bnb_price = 599.0
    print(f"\n{'='*60}")
    print(f"  💵 USD EQUIVALENTS (@ ${bnb_price}/BNB)")
    print(f"{'='*60}")
    for bet in bet_sizes:
        r = results.get(bet)
        if not r:
            continue
        cost_usd = 10 * bet * bnb_price
        net_usd = r["net_pnl"] * bnb_price
        print(f"  {bet:.3f} BNB/bet:  net ${net_usd:+.0f} | "
              f"10-loss cost: ${cost_usd:.0f} {'🟢' if cost_usd <= 30 else '🟡' if cost_usd <= 100 else '🔴'}")

    # Per-day estimate
    daily_bets_est = total / (len(resolved) / 288.0)  # 288 = 5min rounds per day
    print(f"\n{'='*60}")
    print(f"  📅 DAILY ESTIMATES (scaled from {len(resolved)} rounds)")
    print(f"{'='*60}")
    for bet in bet_sizes:
        r = results.get(bet)
        if not r:
            continue
        daily = int(daily_bets_est)
        daily_net = (r["net_pnl"] / len(resolved)) * 288
        print(f"  {bet:.3f} BNB/bet:  ~{daily} bets/day | "
              f"${daily_net * bnb_price:+.0f}/day")

    # Best/worst streak analysis
    print(f"\n{'='*60}")
    print(f"  📈 STREAK ANALYSIS")
    print(f"{'='*60}")
    _, _, max_ws, max_ls, outcomes_ever = run_streak_reversal(
        rounds_data, streak_len=3, bet=0.01
    )
    # Check what triggers the signals
    signal_counts = Counter()
    for i in range(3, len(outcomes_ever)):
        last_3 = [o[1] for o in outcomes_ever[i-3:i]]
        if len(set(last_3)) == 1:
            signal_counts[f"after_{last_3[0]}"] += 1
    print(f"  Signals triggered:")
    for k, v in signal_counts.most_common():
        print(f"    After 3× {k.split('_')[1]}: {v} times")
    print(f"  Longest streaks seen:")
    print(f"    Max win streak:  {max_ws}")
    print(f"    Max loss streak: {max_ls}")

    print(f"\n{'='*60}")
    print(f"  ✅ BACKTEST COMPLETE")
    print(f"{'='*60}")
    print(f"  TL;DR: Streak_reversal over {len(resolved)} rounds:")
    best_roi = max((r["win_rate"], bet) for bet, r in results.items())
    print(f"    Best win rate: {best_roi[0]:.1f}% @ {best_roi[1]:.3f} BNB/bet")
    net_best = max((r["net_pnl"] * bnb_price, r["net_pnl"], bet) for bet, r in results.items())
    print(f"    Best net profit: ${net_best[0]:.0f} ({net_best[1]:+.4f} BNB @ {net_best[2]:.3f}/bet)")
    safe_bet = 0.0645 / 20  # 20 rounds runway
    print(f"    Safe bet at current wallet ($30): {safe_bet:.4f} BNB")
    print()


if __name__ == "__main__":
    main()
