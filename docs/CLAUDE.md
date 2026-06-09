# PancakeSwap Bot — Full Dashboard Requirements

## CRITICAL RULES — READ FIRST
- NEVER drop tables or reset the database (`pancake_bot.db`).
- NEVER delete `.env` or modify wallet keys/API keys.
- You may edit bot code (main.py, config.py, strategies.py, etc.) freely.
- You may create new files for the dashboard, analysis, or testing.
- Do NOT start the bot — the user runs it manually.

## Project Status

Prediction bot on BSC Mainnet running at `0x47F2eB4C393AaBf39a05A85053BDA0AedDf4540F`.
Strategy: **streak_reversal N=2**, bet size 0.002 BNB.
Contract: `0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA`.
Pool ceiling: ~3 BNB (max safe bet 0.1 BNB).
Bankroll: **0.0542 BNB** (~$32).

---

## Files (scattered, need organizing)

### Live bot (Python)
- `main.py` — entry point, loop, auto-select strategy
- `config.py` — constants, ABIs, tiers
- `db.py` — SQLite connection, migrations
- `signals.py` — signal evaluation (span, momentum windows)
- `strategies.py` — streak_reversal, momentum, mean_reversion
- `execution.py` — bet, claim, gas
- `recovery.py` — on-chain bet scan on restart
- `risk_manager.py` — pool payouts, day/week rollover
- `whale_monitor.py` — skip pools <0.1 BNB

### Backtest scripts
- `backtest_variants.py` — multi-variant test (old, sliding window bug)
- `pool_backtest.py` — pool-aware payouts, stateful tracking
- `permission_gate_test.py` — 7/10 filter + cooldowns
- `test_soft_v2.py` — soft protection variants
- `fetch_and_test.py` — rounds_cache + multi-variant
- `backtest_massive.py` — first 3000-round fetch
- `analyze_payouts.py` — pool payout analysis
- `analyze_silent.py` — silent round detection
- `backtest_streak.py` — streak probability

### Data files
- `pancake_bot.db` — SQLite: bet_history, rounds_cache, backtest_results, strategy_log
- `log.txt` — current live bot stdout
- `backtest_3k.log` — first massive backtest output
- `backtest_variants.log` — variants run
- `pool_backtest.log` — pool-aware results
- `fetch_and_test.log` — rounds_cache population + variants
- `fetch_and_test2.log` — stateful N2/N3/N4 results
- `monte_carlo.log` — 100K random simulation
- `fix_n3.log` — N3 fix test

### Config
- `.env` — BSC_PRIVATE_KEY, **BSCSCAN_API_KEY in BSCSCAN_API_KEY="M14G6XX7J31CSY2VM4QCINAKAAIAEXVWW6"**
- `requirements.txt` — deps
- `CLAUDE.md` — this file (overwritten)
- `PROMPT_FOR_CLAUDE.md` — old prompt
- `README.md` — project readme

---

## Strategy Logic

### N = confirmation count
N is the number of consecutive same-direction outcomes required before betting opposite.
- **N=2**: after XX or YY → bet Y or X. Fires ~74 bets/day. Catches short reversals.
- **N=3**: after XXX or YYY → bet Y or X. Fires ~35 bets/day. Misses short reversals.
- **N=4**: after XXXX or YYYY → bet Y or X. Fires ~11 bets/day. Rare but high conviction.

Stateful tracking (always used by live bot, was bugged in early backtests):
- Bet only ONCE per streak
- After a loss, wait for a fresh N-streak before betting again
- No overlapping windows — that inflated loss counts in early analysis

### Why N=2 is the best we found
Tested across 3005 rounds with real pool payouts:
- N=2: 53.6% WR, +4.44% ROI — only variant that beats the market consistently
- N=3: 47.9% WR, -6.67% ROI — enters trends too late
- N=4: 50.8% WR, -0.92% ROI — exact coin flip + pool burn

### Gating tests (all rejected — reduced profit vs raw N2)
We tested 3 gating strategies to block bad bets. All failed:

1. **7/10 pre-entry gate** — if last 10 rounds are 7+/3+, skip. Blocked 69% of bets, cut profit 23%.
2. **Soft v2** — cooldown after 2 losses, same-side lock, emergency 4-loss pause. Lower WR at more bets.
3. **Cooldown only** — 3-round pause after 2 losses. Had no effect (trends outlast 3 rounds).

**Verdict from testing: raw N2 is better than any gated version.** The gate protects against rare loss streaks but costs profit every single day.

---

## Backtest Results (3005 rounds, real pool payouts)

| Variant | Bets | Win% | ROI/bet |
|---|---|---|---|
| N2 raw | 765 | 53.6% | +4.44% |
| N2 + gate (7/10) | 319 | 53.9% | +5.14% |
| N2 + cooldown only | ~noise | ~50.9% | ~-0.26% |
| N2 + soft v2 | 963 | 52.8% | +2.87% |
| N3 raw | 355 | 47.9% | -6.67% |
| N3 + gate (60%) | 117 | 53.0% | +3.33% |
| N4 raw | 185 | 50.8% | -0.92% |
| N4 + gate (65%) | 117 | 54.7% | +6.67% |
| N5 raw | 91 | 49.5% | -3.57% |
| mean_rev_0.2 | 623 | 50.2% | -1.93% |
| mean_rev_0.3 | 342 | 49.4% | -3.64% |
| momentum_LB4 | 1449 | 49.8% | -2.87% |
| always_DOWN | 3005 | 50.8% | -0.98% |
| always_UP | 3005 | 49.2% | -4.02% |

### Historical round stats
- Max consecutive UP: 17 (657→667 BNB, +1.5%, 85 min)
- Max consecutive DOWN: 10 (643→633 BNB, -1.6%, 50 min)
- Most rounds move <0.3%
- ~2700 resolved rounds over ~10 days
- UP/DOWN split: 49.2%/50.8%

### Monte Carlo (100K simulations)
Random 765 bets average 388.4 wins (50.8%). N2 got 410 wins (53.6%).
p-value = 0.065 — promising but not statistically significant.

---

## Bug History

1. **Claim ABI**: `claimMultiple(uint256[])`→`claim(uint256[])`. Fixed in config.
2. **Gas**: Default too high for small bets. Now 0.05 Gwei.
3. **Strategy threshold**: 40→15 resolved rounds for auto-select.
4. **Overlapping streak bets**: Backtest bug (sliding window inflated losses). Fixed with stateful tracking. Live bot was always correct.
5. **Pool-aware payouts**: Added pool factor to backtest. Minimal impact (most rounds near 50/50).

---

## Dashboard Requirements

### Stack
- **Backend**: Python Flask, single `server.py`, reads SQLite
- **Frontend**: React SPA in single `dashboard.html`, CDN deps (Tailwind, Recharts)
- **Run**: `python3 server.py` → `http://localhost:5000`
- **Style**: Dark theme, shadcn/ui vibe, responsive

### API Endpoints
- `GET /api/status` — live bot state (bankroll, epoch, strategy, PnL today)
- `GET /api/bets?limit=N` — recent bets with outcomes
- `GET /api/rounds?limit=N` — recent resolved rounds
- `GET /api/stats` — aggregate metrics
- `GET /api/backtest` — full variant comparison table
- `GET /api/simulate?bankroll=X&bet_size=Y&strategy=N&rounds=Z` — run simulation, return equity curve + max drawdown
- `GET /api/pool` — current pool state

### Pages/Sections
1. **Live Status** — wallet, bankroll, bet, epoch, strategy, today W/L/PnL
2. **Performance** — all-time stats, best/worst streak, daily PnL chart (30 days)
3. **Strategy Table** — sortable variant comparison (from backtest_results table)
4. **Timeline** — scatter/line of recent bets, colored by win/loss, tooltips
5. **History** — streak distribution, max runs, frequency charts
6. **Simulator** — inputs: bankroll, bet size, N, rounds. Output: equity curve, max DD, ROI
7. **Pool Monitor** — current pool, trend, bull/bear ratio
8. **Audit Log** — bug history display

### Data source
SQLite at `~/pancake_bot/pancake_bot.db`:
- `bet_history` — epoch, amount, direction, result, realized_pnl, tx_hash, created_at
- `rounds_cache` — epoch, lock_price, close_price, bull_amount, bear_amount, total_amount, oracle_called, outcome
- `backtest_results` — variant, bets, wins, losses, win_rate, roi_pct
- `strategy_log` — strategy switches, timestamps

---

## To Build
1. `server.py` — Flask REST backend
2. `dashboard.html` — React SPA (inline, CDN)
3. Optional: organize backtest scripts into `/backtests/` folder
