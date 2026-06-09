# PancakeSwap Prediction Market Research

**111 days. 31,426 rounds. 1,290,047 bet events. 7 hypotheses. 0 edges.**

Every strategy was tested with no lookahead, walk forward splits, statistical significance correction, and an adversarial audit by 13 independent agents. The harness itself was audited. Three defects were found and fixed before any conclusion was accepted.

The answer is honest. There is no deployable edge for a home bot in this market.

---

## The scale

Most prediction market research stops at 500 rounds and a spreadsheet. This didn't.

- **31,426 rounds** fetched from the chain and validated. Each round's event logs must reproduce the chain's final pools exactly or it's excluded. 1 round of 31,427 failed.
- **1.29 million individual bet events** reconstructed from on chain logs using a free public RPC. Every wallet, every side, every amount, every block.
- **111 continuous days.** Not a simulated window. Real market conditions across bull, chop, and trend.
- **8 hypothesis families**, each with multiple variants and two timing modes. 124 total cells tested.
- **Adversarially audited** by a 13 agent panel that independently verified the code, the statistics, and the results. Three confirmed defects fixed before publication.

---

## What was tested and what died

| What | How much data | Verdict |
|---|---|---|
| Streak reversal, momentum, mean reversion (80 rule variants) | 9,845 rounds | 0 of 80 survive. Exact run length math shows every fade depth wins 50.2% right at a coin flip. |
| Time of day and volatility regime conditioning | 9,845 rounds | Dead. The one screen hit was a false positive that failed causal retesting. |
| Cross asset lead (BTC momentum before BNB lock) | 9,845 rounds | All 26 variants lose money. Best p value is 0.35. |
| Value betting the underdog on honest pre lock pools | **21,322 out of discovery rounds** | **2.3% per bet.** Statistically significant in the wrong direction. |
| Copying bot 1 when its bet is visible 3+ seconds before lock | 2,916 out of sample bets | **1.4% per bet.** The discovery month was luck. |
| Copying other sharp wallets | 444 wallets with 150+ bets each | The 3 profitable wallets all bet at T 0.5s. Uncopyable. |
| What a private node gives you | 31,426 rounds | Every rule constructible from last block data loses 2.9 to 4.1% per bet. |

---

## The one real signal (and why you can't use it)

A wallet made **+129 BNB over 89,000 bets** at a 48.2% win rate. We found 3,122 of its bets in our window.

**It is genuinely skilled.** It bets sides the crowd prices at 47.0% and wins 49.8%. That is +2.8 points of real selection ability. p equals 0.001. This is not variance.

**But it cannot be copied.** Its median entry is T 1.4 seconds before lock. We tested every reconstructable feature at every cutoff. Nothing predicts its picks. The 3 point signal lives in the final 400 milliseconds or off chain entirely. A private node gives you a better view of the same data. The data says no.

---

## Why the market holds

The treasury takes 3%. Gas at small stakes adds roughly 0.9%. You need roughly 4% edge to break even.

The crowd's pricing error is real. Underdogs win 47.8% of the time. The pool implies roughly 46%. That 2 point gap is smaller than the 4 points the costs demand.

The few actors who beat it do one thing: final block execution. Their bets land in the lock block itself, sequenced ahead of the keeper transaction. That is MEV adjacent infrastructure. Private relayers. Validator relationships. Not a selection rule you can find in the data or deploy from a VPS.

---

## The real deliverable

The research platform itself is worth more than the $100 we didn't lose finding this out.

The repo contains:

- **research/** — 20+ scripts implementing the full hypothesis battery with no lookahead timing, walk forward splits, FDR correction, bootstrap CIs, and adversarial destruction tests
- **backtests/** — bot teardown tools, oracle latency tests, value betting analysis, pool reconstruction
- **docs/** — Full reports including the final audited study

Any future hypothesis in this market is a one hour test. Fetch the data. Run the harness. Read the honest answer.

---

## Reproduce everything

```bash
cd ~/pancake_bot && source venv/bin/activate
python3 -m research.run_all                    # inventory and full battery
python3 -m research.fetch_bets2                # order flow events
python3 -m research.prelock_from_bets          # honest pre lock table
python3 -m research.h4_value                   # value bands on validated data
python3 -m research.h6_flow                    # bot 1 and wallet sweep
python3 -m research.fetch_rounds_ext 21600     # extend the window
python3 -m research.h7_extended                # decisive out of sample test
```

All run logs: `research/out/*.log`

---

## Bottom line

**Don't trade this market from a home setup.** The rake is too high, the inefficiency is too thin, and the actors who do win are playing a different game with infrastructure you cannot buy for less than the edge is worth.

The scripts are MIT. Use them on any on chain prediction market. The methodology travels. The answer might differ.

MIT License
