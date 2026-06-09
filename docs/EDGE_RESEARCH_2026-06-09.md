# Edge Research — Final Report (2026-06-09)

**Question:** Is there a genuinely profitable, deployable edge in PancakeSwap BNB
prediction at home-bot latency/capital — or can we prove there isn't?

**Answer: there is no deployable edge. Do not trade this market.** Every
hypothesis family was tested on adequate samples with pre-registered bars
(+ROI net of 3% rake & gas, p<0.05 vs the correct null, n≥150, out-of-sample
positive, executable at T-2s). Nothing cleared it. The one statistically-real
phenomenon found (bot #1's ~+2pt selection skill) is structurally uncapturable
at our latency — proven by direct out-of-sample test, not assumption.

## Methodology (what makes these numbers trustworthy)
- **Data:** 31,426 validated rounds over 111 days (9,845 cached + 21,581
  extended on-chain), with **1.29M individual bet events** reconstructed from
  logs. Validation = per-round event sums must reproduce the chain's final
  pools exactly; 1 round of 31,427 failed and was excluded.
- **Timing model verified:** `lock(t)==close(t-1)` on all 9,844 contiguous
  pairs; exact per-epoch lock timestamps fetched (median cadence 306s, max
  330s); block↔time via 60-point piecewise anchors (±~1s).
- **Statistics:** payouts at realized final-pool odds net of 3% fee + gas;
  null = random side on the same rounds at real odds (analytic form verified
  against MC to ≤0.004 by an independent audit); BH-FDR across every battery;
  bootstrap CIs; walk-forward splits; candidates additionally face destruction
  tests (causal re-fit, quarter stability, drop-top-winners, 2×gas +
  self-dilution, sign-flip placebo).
- **The harness itself was adversarially audited** by a 13-agent panel
  (independent lookahead/stats/code reviewers + refutation verifiers). Core
  machinery verified sound; 3 confirmed defects (H3 momentum off-by-one, H2
  tercile leak, screen-gate circularity) were fixed or neutralized before any
  conclusion below was accepted. Break-even win rate at even pools net of gas
  is **52.0%**, not the folk 51.5%.

## Results by hypothesis

| # | Hypothesis | Spec (no-lookahead) | n | Result | Verdict |
|---|---|---|---|---|---|
| H1 | Streaks/momentum/reversal/prior-crowd/pool-size/interactions (40 rules × 2 timing modes) | features from resolved rounds only (STRICT ≤t−2; NEAR ≤t−1) | 9,845 rounds | 0/80 cells pass FDR+OOS; exact run-length math: fade-k win% = 50.2±0.6 for k≤6 | **DEAD** |
| H2 | Time-of-day | exact UTC lock times | 9,845 | no hour survives BH (best 8h UTC, p.adj 0.25) | **DEAD** |
| H2c | Vol-regime conditioning | trailing-12 vol terciles, lagged | 3,269 | screen hit `lovol momentum-follow` (+1.13%, p.adj .029) **destroyed**: causal cutoffs → train +0.2%/test −6.5%; bootstrap CI [−2.3,+5.4]; works at lag-2 but loses at lag-1 (mechanistically incoherent) | **DEAD (false positive of the search)** |
| H3 | Cross-asset lead (BTC/BNB 1m momentum, divergence) | only klines closed ≤ lock−2s | 9,845 | after off-by-one fix: all 26 cells −ROI, best p.adj 0.35 | **DEAD** |
| H4 | Value/underdog on honest pre-lock pools | decide on reconstructed T-2/3/5s pool, paid final odds | **21,322 out-of-discovery rounds** (+9,824 discovery) | any-underdog **−2.21% [−3.60,−0.78]**; 35-48 band **−2.30% [−4.21,−0.38]**; deep dogs −0.67% [−3.89,+2.53] | **DEAD — significantly negative** |
| H5 | Bot #1's selection signal | full bet history from events (12.3k bets across 111d) | 3,122 bets (34d) / ~9.8k (111d) | skill vs final-implied **+2.8pts, p=0.001** — REAL, but: ROI CI [−1.1,+6.3] (thin), oscillates by month (+3.1/+0.6/+1.2/+3.3pts), no pre-lock-observable filter found beyond "deep dog exists at T-2s" (entered-dog vs skipped-dog outcome delta z=0.83) | **Real skill, not extractable by us** |
| H6 | Copy/flow: sharp wallets | per-wallet win vs implied, 444 wallets ≥150 bets, BH-FDR | 444 wallets | 3 survive FDR — **all bet at median T-0.5s** (uncopyable); early-betting "winners" don't survive FDR | **DEAD** |
| H7 | **Copy bot #1 when visible ≥3s** | copy its side at T-2s, final odds, our gas | discovery 1,2k: +2.9%; **extension 2,916: −1.40% [−5.17,+2.50] p=0.76** | discovery month was luck | **DEAD — failed out-of-sample** |

Previously settled (prior sessions, consistent with everything above): oracle
latency directional edge dead at home latency (49.3% on 2k rounds); all live
bot strategies (streak_reversal N2 etc.) −EV; Kelly = 0.

## Why the market holds
The rake is 3% plus ~0.9% gas at our stake. The crowd's pricing error
(underdogs win 47.8% vs implied ~46%) is real but ~2pts — smaller than the
~4pts the costs demand at ~2.1× payouts. The few actors who do beat it
(3 wallets of 444, plus bot #1) all do it with **last-half-second execution**,
which both (a) reads the pool after we can act and (b) is the very thing that
arbitrages away anything visible earlier. At T-2s, the observable state
contains no exploitable signal — we measured this directly on 21k fresh rounds.

## Recommendations
1. **Do not deploy capital on any current strategy.** The live bot's
   streak_reversal N2 is arithmetically dead (its trigger's conditional win
   rate is 49.8–50.5% at every depth). Keep it paused / paper-only.
2. **Keep the research platform** — `research/` now contains: full honest
   pre-lock reconstruction (validated to chain), 1.29M-event order-flow
   dataset, wallet scanner, and an audited stats harness. Any future
   hypothesis is a one-hour test, not a month of doubt.
3. The only theoretically-open door is **sub-second execution
   infrastructure** (private node + co-located signer betting at T-0.5s),
   which is an infrastructure bet, not a signal bet — out of scope for a home
   bot, capital-intensive, and competing against incumbents on their turf.
4. If you ever want to revisit: `bsc.rpc.blxrbdn.com` serves 211 days of logs
   free; `python3 -m research.fetch_bets2` + `h7_extended` re-runs everything.

## Reproduce
```bash
cd ~/pancake_bot && source venv/bin/activate
python3 -m research.run_all                    # inventory + H1-H5 batteries
python3 -m research.fetch_bets2                # order-flow events (deep node)
python3 -m research.prelock_from_bets          # honest pre-lock table
python3 -m research.h4_value                   # value bands, validated-only
python3 -m research.h6_flow                    # bot1 + wallet sweep
python3 -m research.fetch_rounds_ext 21600     # extend window
python3 -m research.h7_extended                # decisive OOS test
python3 -m research.candidate_lovol            # candidate destruction example
```
Logs of every run: `research/out/*.log`.
