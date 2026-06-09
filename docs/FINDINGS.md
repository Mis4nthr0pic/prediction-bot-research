# PancakeSwap Prediction — Research Findings

_Last updated: 2026-06-09. All numbers from on-chain data + the scripts in `backtests/`._

> **⚠️ SUPERSEDED on key points by [EDGE_RESEARCH_2026-06-09.md](EDGE_RESEARCH_2026-06-09.md)**
> (111-day / 31k-round / 1.29M-bet-event study, adversarially audited):
> - The §4b "extracted rule" (35–48% underdog band) is **−2.30%/bet, CI [−4.21,−0.38]**
>   on 21k out-of-discovery rounds with honest pre-lock pools — **do not deploy**.
> - §5/§6's "copy bot #1" path was tested directly (copy when its bet is visible
>   ≥3s before lock): **−1.40%/bet OOS, p=0.76** — the copy edge does not exist.
> - Bot #1's selection skill IS real (+2.8pts, p=0.001, 12k bets) but oscillates
>   monthly and is only monetizable at its T-1.4s execution and 0.057 BNB sizing.
> - Verdict: **no deployable edge at home latency; don't trade this market.**

## TL;DR

- **Our own strategies have no durable edge.** Over ~10k rounds, every variant (incl. the
  live `streak_reversal N2`) loses to the 3% rake. N2's "+2.3%" was overfitting to a lucky
  3k-round window; on 10k it's **−5.2%/bet**. Optimal Kelly fraction = 0 for all.
- **Two real bots, two edges:**
  - **Bot #1** `0xc2fa…0491` — **value / fade-the-favorite. STILL ALIVE & profitable** (+129 BNB).
  - **Bot #2** `0xd8b5…08e6c` — **directional / oracle-latency. DEAD** (quit ~10 months ago).
- **Oracle-latency edge is dead at our latency.** No-lookahead test (spot at lock−5s vs the
  Chainlink lock price) over 2,000 rounds: **49.3% win rate, −5.2%/bet, p=0.73.** A 400-round
  window looked like 53.8% — that was small-sample noise; a 1-minute-kline version showed
  57.8% — that was **lookahead bias**. Both vanished under rigor.
- **Copy bot #1, never bot #2.** Bot #2's bigger lifetime profit (+258 BNB) is a tombstone —
  it earned it then quit because the edge died.
- **Bot #1's edge is real selection skill** (+3.1 pts over the crowd's pricing), but it is
  **thin, capital-hungry, and hard to capture** at small size. Deploy only tiny, ½-Kelly,
  and forward-test before trusting it.

---

## 1. The game

PancakeSwap Prediction (BNB, 5-min rounds). You bet UP/DOWN before lock; settle on the
Chainlink BNB/USD feed (close vs lock). Pari-mutuel: winners split the pool minus a **3%
treasury fee**. Even pool pays ~1.94×. **Break-even win rate ≈ 51.5%.** The market is
~50/50 (49.2% UP / 50.8% DOWN over 10k rounds), so direction prediction is ~efficient and
the rake makes naive betting net-negative.

## 2. Our strategies (`quant_backtest.py`, 9,845 rounds)

| Variant | ROI/bet | OOS | p-val | Kelly | verdict |
|---|---|---|---|---|---|
| streak_rev_N2 (the live bot) | **−5.2%** | +4.0% | 0.72 | 0 | overfit, no edge |
| value_underdog_2.1 | −0.9% | +2.1% | **0.04** | 0 | significant but still −EV |
| always_DOWN | −3.6% | −1.8% | — | 0 | — |

Every strategy: negative EV/bet, full-Kelly 0. **Do not size up `streak_reversal`.**

## 3. Bot #2 — directional / oracle latency (DEAD)

EOA, ~83k rounds, +258 BNB, **53.54%** win rate (above break-even = a real directional edge),
**stopped ~10 months ago** (active epochs ~210k–400k; now drained to ~0.001 BNB).

We tested whether that edge survives today (`oracle_latency_test.py`): does Binance spot,
read **strictly before lock**, predict the Chainlink settle direction?

| Sample | Method | Win% | Note |
|---|---|---|---|
| 1-min kline | spot vs oracle | 53.8 / 57.8% | **lookahead** (kline close is after lock) — mirage |
| 400 rounds | spot at lock−5s | 51.8 / 53.9% | small-sample **noise** |
| **2,000 rounds** | **spot at lock−5s** | **49.3% (−5.2%/bet, p=0.73)** | **DEAD** |

The edge got arbitraged away (oracle + bots got faster). At the ~5s-before-lock latency a
home bot can realistically hit, there is nothing left. **Don't build on this.**

## 4. Bot #1 — value / fade-the-favorite (ALIVE) — full teardown

`bot1_deep.py`, 645 recent resolved bets (consistent with its 48.22% / +129 BNB lifetime).

- **Win rate 49.8%**, **ROI +4.15%/bet**, net +26.8 stake-units.
- **Side bias: 66% DOWN / 34% UP** — because the crowd over-bets UP, so DOWN is the value
  underdog more often. (It's a *consequence* of fading the favorite, not a rule.)
- **Selective:** bets only ~7% of rounds; pool size median 2.2 BNB.
- **Sizing:** median 0.050 BNB (range 0.017–0.23), slight up-scaling on bigger edges
  (corr(size, opponent-share) = +0.19 ≈ mild Kelly).

### 4a. The edge SOURCE (the crucial test)

> It bets sides the crowd prices at **46.7%** (avg final pool share) and **wins 49.8%** —
> **+3.1 points of real selection skill** over the market. At ~2.1× payouts, that 3-pt edge
> is the +4%/bet. This is NOT just collecting variance; it genuinely picks underdogs that
> win more often than the pool implies.

### 4b. The sweet spot (where the money is)

| Final pool share of its side | % of bets | Win% | ROI/bet |
|---|---|---|---|
| <35% (deep dog) | 4% | 32% | +1.5% |
| **35–42%** | 20% | 45% | **+10.9%** |
| **42–48%** | 34% | 51% | **+8.9%** |
| ~50% (even) | 20% | 54% | +5.4% |
| **>52% (favorite)** | 22% | 52% | **−9.7%** ❌ |

**The extracted rule:** bet the **underdog (minority) side when it holds ~35–48% of the
pool** (≈2.1–2.9× payout). **Skip deep dogs (<35%)** and **never bet favorites (>52%)** —
those lose. Size small, ½-Kelly, mild up-scaling on bigger edges.

### 4c. Risk profile (sized for a SMALL bank)

- Longest losing streak: **6 in a row**.
- Max drawdown over 645 bets: **13× your bet size** (at 0.005 BNB ≈ 0.067 BNB underwater —
  ~40% of a 0.17 BNB / $100 bank).
- ~50% of bets lose the full stake. Win payout median 2.08×.

## 5. Problems with copying bot #1 (read before funding)

1. **The sweet-spot band is the FINAL pool share — which you cannot see when you bet.**
   The pool **drifts hard toward balance** in the final seconds (collector data: 90%→47%,
   69%→55%, 54%→47%). So a side at 30% when you bet may be 45% at lock. You must estimate
   the final share from a noisy pre-lock snapshot → mis-selection → the edge degrades. **This
   is the #1 problem.** (`collect_pool_snapshots.py` is gathering exactly this data to measure
   how badly.)
2. **The edge is thin (~4%/bet) and high-variance.** 13× drawdowns on a $100 bank are brutal.
   Mandatory ½-Kelly, tiny stakes; growth is slow and ruin is real if you over-size.
3. **Capital mismatch.** Bot #1 bets 0.05 BNB (big bank). You can't — bet ~0.003–0.005 BNB,
   which makes the absolute profit small (~+$0.1/bet) and bumps into the 0.001 contract min.
4. **The favorite band loses (−9.7%).** Imperfect copying that drifts into >52% bets bleeds.
   Be strict: underdog band only.
5. **Execution.** You must read the near-final pool and bet in the same ~5s window, reliably,
   every selected round. Less latency-critical than bot #2, but still real.
6. **Edge decay / adverse selection.** It works because the crowd over-favors favorites; if
   more value bots pile in, the edge shrinks. It has survived 89k rounds, but it's not a law.

## 6. How to deploy $100 conservatively (if you do)

1. **Don't** run the current live `streak_reversal` strategy — it's −EV (pause it).
2. Run `collect_pool_snapshots` for ~1 day first; check **pool drift** and run
   `value_backtest` to confirm the underdog-band edge survives on *pre-lock* (honest) data.
3. If it does: bet **only** the underdog when its pre-lock share is ~35–48%, **DOWN-leaning**,
   at **lock−~5s**, size **0.003–0.005 BNB (½-Kelly)**, **never** the favorite.
4. **Forward-test live for a few hundred bets** and confirm you reproduce ~+3 pts of skill
   before scaling. If your live win-rate ≈ your bets' implied share, you have NO skill (the
   drift ate it) → stop.
5. Hard stops: daily-loss limit, max drawdown, and the single-instance lock are already in
   `risk_manager.py` / `single_instance.py`.

## 7. The honest bottom line

Bot #1's edge is **real but small and hard to capture at your size**. Best case is a slow,
disciplined ½-Kelly grind; worst case the pre-lock drift eats the edge and you bleed to the
rake. Treat the $100 as **R&D with a measured, forward-tested edge — not a sure thing.** The
durable asset you now have is the research platform (dashboard, 10k harness, on-chain bot
teardown, pre-lock collector, no-lookahead discipline) that lets you vet any future edge in
an hour instead of losing money to find out.

## 8. Reproduce everything

```bash
cd ~/pancake_bot && source venv/bin/activate
python3 -m backtests.fetch_rounds 10000            # refresh the round cache
python3 -m backtests.quant_backtest                # our strategies (no edge)
python3 -m backtests.investigate_bot <addr> 10000  # teardown any bettor
python3 -m backtests.bot1_deep                     # bot #1 deep teardown
python3 -m backtests.oracle_latency_test 3000      # is the directional edge alive?
python3 main.py --collect                          # gather pre-lock pool data (no bets)
python3 -m backtests.value_backtest                # value edge on honest pre-lock data
python3 -m dashboard.server                        # dashboard at http://localhost:5000
```
