# PancakeBot Research

**31,426 rounds. 1.29M bet events. 7 hypotheses. 111 days.

One honest answer: there is no deployable edge for a home bot.**

Every strategy was tested with no-lookahead spec, walk-forward out-of-sample splits, Benjamini-Hochberg FDR correction, and an adversarial audit. The one statistically real signal (bot #1, +2.8 pts skill, p=0.001) lives at T-0.5s execution — structurally uncapturable without MEV-adjacent infrastructure that costs more than the edge itself.

## Results summary

| Hypothesis | n | Verdict |
|---|---|---|
| Streaks/momentum/reversal (80 rules) | 9,845 rounds | Dead — 0/80 pass |
| Time-of-day/vol regimes | 9,845 | Dead |
| Cross-asset (BTC/BNB lead) | 9,845 | Dead |
| Value/underdog on honest pre-lock pools | 21,322 out-of-discovery | **−2.3%/bet** |
| Bot #1 selection signal | 12,302 bets | Real skill, not extractable |
| Copy bot #1 (visible >=3s before lock) | 2,916 OOS | **−1.4%/bet** — luck |
| Sharp wallet copy | 444 wallets | All winners bet at T-0.5s — uncopyable |
| Private-node simulation | 31k rounds | Every constructible rule loses 2.9-4.1%/bet |

## Why the market wins

The 3% rake + ~0.9% gas at small stake demands ~4% edge to break even. The crowd's pricing error (underdogs win 47.8% vs implied ~46%) is real but ~2pts — smaller than the costs. The few actors who beat it use sub-second, final-block execution that is invisible to on-chain reconstruction.

## Reproduce

```bash
cd ~/pancake_bot && source venv/bin/activate
python3 -m research.run_all              # inventory + H1-H5 batteries
python3 -m research.fetch_bets2          # order-flow events (deep node)
python3 -m research.prelock_from_bets    # honest pre-lock table
python3 -m research.h4_value             # value bands, validated-only
python3 -m research.h6_flow              # bot1 + wallet sweep
python3 -m research.fetch_rounds_ext 21600  # extend window
python3 -m research.h7_extended          # decisive OOS test
```

## Repository structure

```
research/        — All hypothesis scripts and analysis harness
docs/            — Full research reports
backtests/       — Earlier teardown and investigation scripts
```

## The real outcome

The research platform itself is the deliverable. Any future hypothesis in this market is a one-hour test, not a month of doubt. The scripts, data integrity checks, statistical methodology, and adversarial audit framework are reusable for any on-chain prediction market.

## License

MIT
# prediction-bot-research
