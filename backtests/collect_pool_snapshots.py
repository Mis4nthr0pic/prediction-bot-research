"""
Pre-lock pool snapshot collector — the honest data for value-betting research.

Polls the prediction contract and, for each round, records the pool split a few
seconds BEFORE lock (the realistic last-second bet point), then fills in the
final at-lock pool + outcome once the round resolves. Read-only, NO private key,
NO bets — safe to run for days.

Run from project root:
    python3 -m backtests.collect_pool_snapshots
Stop with Ctrl+C. Results land in the pool_snapshots table; analyze with
    python3 -m backtests.value_backtest
"""
import time

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

from config import PREDICTION_V2, PREDICTION_ABI
import db

RPCS = [
    "https://bsc.publicnode.com",
    "https://bsc-dataseed1.defibit.io/",
    "https://bsc-dataseed1.ninicoin.io/",
    "https://bsc-dataseed.binance.org/",
]
SNAP_WINDOW = 7.0     # snapshot at the realistic bet point (~T-6s: latest a tx can
                      # confirm before lock on BSC's ~3s blocks)
POLL = 1.0            # seconds between polls
_RPC_TIMEOUT = 4      # short, so a slow node doesn't blow past the snapshot window


def _contract(rpc):
    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": _RPC_TIMEOUT}))
    try:
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    except Exception:
        pass
    return w3.eth.contract(address=Web3.to_checksum_address(PREDICTION_V2),
                           abi=PREDICTION_ABI)


_contracts = []
for _rpc in RPCS:
    try:
        _contracts.append(_contract(_rpc))
    except Exception:
        pass

_good = [0]   # sticky index of the last RPC that worked (try it first)


def _call(fn_name, *args):
    """Read across RPCs, trying the last-good node first; returns result or None."""
    n = len(_contracts)
    for k in range(n):
        idx = (_good[0] + k) % n
        try:
            r = getattr(_contracts[idx].functions, fn_name)(*args).call()
            _good[0] = idx
            return r
        except Exception:
            continue
    return None


def _round(epoch):
    d = _call("rounds", epoch)
    if not d:
        return None
    return {"epoch": d[0], "lock_ts": d[2], "lock_price": d[4] / 1e8,
            "close_price": d[5] / 1e8, "total": d[8] / 1e18,
            "bull": d[9] / 1e18, "bear": d[10] / 1e18, "oracle": bool(d[13])}


def resolve_pending():
    for ep in db.get_unresolved_snapshot_epochs():
        rd = _round(ep)
        if not rd or not rd["oracle"] or rd["lock_price"] <= 0 or rd["close_price"] <= 0:
            continue
        if rd["close_price"] == rd["lock_price"]:
            outcome = "TIE"
        else:
            outcome = "UP" if rd["close_price"] > rd["lock_price"] else "DOWN"
        db.resolve_pool_snapshot(ep, rd["bull"], rd["bear"], rd["total"],
                                 rd["lock_price"], rd["close_price"], outcome)
        c = db.pool_snapshot_counts()
        print(f"  ✓ resolved epoch {ep}: {outcome}  "
              f"(pre 🐂{db.get_pool_snapshots(1)[0]['pre_bull_pct']*100:.0f}% → "
              f"final 🐂{(rd['bull']/(rd['total'] or 1))*100:.0f}%)  "
              f"[{c['resolved']} resolved]")


def main():
    if not _contracts:
        print("No working RPC."); return
    print("🔎 Pre-lock pool snapshot collector (read-only, no bets, no key)")
    print(f"   snapshot window: last {SNAP_WINDOW:.0f}s before lock | poll {POLL}s")
    print("   Ctrl+C to stop.\n")
    db.init_db()
    last_status = 0
    while True:
        try:
            cur = _call("currentEpoch")
            if cur:
                rd = _round(cur)
                if rd and rd["lock_ts"]:
                    ttl = rd["lock_ts"] - time.time()
                    if 0 < ttl <= SNAP_WINDOW and not db.has_pre_lock_snapshot(cur):
                        if db.save_pre_lock_snapshot(cur, ttl, rd["lock_ts"],
                                                     rd["bull"], rd["bear"], rd["total"]):
                            pct = (rd["bull"] / (rd["total"] or 1)) * 100
                            print(f"  📸 snapshot epoch {cur}  T-{ttl:.1f}s  "
                                  f"pool {rd['total']:.2f} BNB  🐂{pct:.0f}%/🐻{100-pct:.0f}%")
            resolve_pending()
            now = time.time()
            if now - last_status > 60:
                c = db.pool_snapshot_counts()
                print(f"  … {c['total']} snapshots ({c['resolved']} resolved, "
                      f"{c['pending']} awaiting outcome)")
                last_status = now
            time.sleep(POLL)
        except KeyboardInterrupt:
            c = db.pool_snapshot_counts()
            print(f"\n  ⏹️  Stopped. {c['total']} snapshots ({c['resolved']} resolved).")
            print("     Analyze: python3 -m backtests.value_backtest")
            break
        except Exception as e:
            print(f"  ⚠️  {e}")
            time.sleep(POLL)


if __name__ == "__main__":
    main()
