"""
Reverse-engineer another bettor's strategy straight from the chain.

For a target address, batch-reads ledger(epoch, addr) over a recent epoch range
to find its bets (side + amount), cross-references rounds(epoch) for the pool
split + outcome, and reports: win rate, underdog vs favorite tendency, average
payout on wins, sizing, and net P&L. Read-only, no key.

    python3 -m backtests.investigate_bot 0x<address> [n_epochs]
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
SEL_LEDGER = "7285c58b"   # ledger(uint256,address)
SEL_ROUNDS = "8c65c81f"   # rounds(uint256)
SEL_CUR = "76671808"      # currentEpoch()
RPCS = [
    "https://bsc.publicnode.com",
    "https://bsc-dataseed1.defibit.io/",
    "https://bsc-dataseed1.ninicoin.io/",
    "https://bsc-dataseed.binance.org/",
]
BATCH = 100


def _w(h, i):
    return int(h[i * 64:(i + 1) * 64] or "0", 16)


def _signed(v):
    return v - (1 << 256) if v >= (1 << 255) else v


def _post(payload, rpc_idx):
    for k in range(len(RPCS)):
        try:
            r = requests.post(RPCS[(rpc_idx + k) % len(RPCS)], json=payload, timeout=20)
            d = r.json()
            if isinstance(d, list):
                return d
        except Exception:
            continue
    return []


def _current_epoch():
    d = _post([{"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                "params": [{"to": PRED, "data": "0x" + SEL_CUR}, "latest"]}], 0)
    return int(d[0]["result"], 16) if d else None


def ledger_batch(epochs, addr, idx):
    addr_pad = addr.lower().replace("0x", "").rjust(64, "0")
    payload = [{"jsonrpc": "2.0", "id": ep, "method": "eth_call", "params": [
        {"to": PRED, "data": "0x" + SEL_LEDGER + f"{ep:064x}" + addr_pad}, "latest"]}
        for ep in epochs]
    out = {}
    for item in _post(payload, idx):
        res = item.get("result", "")
        h = res[2:] if res.startswith("0x") else res
        if len(h) >= 3 * 64:
            pos, amt, claimed = _w(h, 0), _w(h, 1), _w(h, 2)
            if amt > 0:
                out[item["id"]] = {"position": pos, "amount": amt / 1e18, "claimed": bool(claimed)}
    return out


def _rounds_from_cache(epochs):
    """Pull round data from the local rounds_cache (complete, no RPC)."""
    import db
    out = {}
    for i in range(0, len(epochs), 800):
        chunk = epochs[i:i + 800]
        conn = db.get_conn()
        qm = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"SELECT epoch,lock_price,close_price,bull_amount,bear_amount,"
            f"total_amount,oracle_called FROM rounds_cache WHERE epoch IN ({qm})",
            chunk).fetchall()
        conn.close()
        for r in rows:
            out[r[0]] = {"lock": r[1] or 0, "close": r[2] or 0, "bull": r[3] or 0,
                         "bear": r[4] or 0, "total": r[5] or 0, "oracle": bool(r[6])}
    return out


def rounds_batch(epochs, idx):
    payload = [{"jsonrpc": "2.0", "id": ep, "method": "eth_call", "params": [
        {"to": PRED, "data": "0x" + SEL_ROUNDS + f"{ep:064x}"}, "latest"]} for ep in epochs]
    out = {}
    for item in _post(payload, idx):
        res = item.get("result", "")
        h = res[2:] if res.startswith("0x") else res
        if len(h) >= 14 * 64:
            lock, close = _signed(_w(h, 4)) / 1e8, _signed(_w(h, 5)) / 1e8
            out[item["id"]] = {"lock": lock, "close": close, "total": _w(h, 8) / 1e18,
                               "bull": _w(h, 9) / 1e18, "bear": _w(h, 10) / 1e18,
                               "oracle": _w(h, 13) != 0}
    return out


def main(addr, n, end=None):
    end = end or _current_epoch()
    if not end:
        print("RPC failed"); return
    lo = max(end - n, 1)
    epochs = list(range(lo, end))
    print(f"Scanning {addr} over epochs [{lo},{end}) — {len(epochs)} rounds...")

    # 1) find this address's bets via ledger
    bets = {}
    batches = [epochs[i:i + BATCH] for i in range(0, len(epochs), BATCH)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(ledger_batch, b, addr, i): i for i, b in enumerate(batches)}
        for f in as_completed(futs):
            bets.update(f.result())
    print(f"Found {len(bets)} bets by this address.")
    if not bets:
        print("No bets in range."); return

    # 2) round data — prefer the local rounds_cache (complete), chain for the rest
    be = sorted(bets)
    rounds = _rounds_from_cache(be)
    missing = [ep for ep in be if ep not in rounds]
    if missing:
        rb = [missing[i:i + BATCH] for i in range(0, len(missing), BATCH)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(rounds_batch, b, i): i for i, b in enumerate(rb)}
            for f in as_completed(futs):
                rounds.update(f.result())
    print(f"  round data: {len(rounds)}/{len(be)} (cache+chain)")

    # 3) analyze
    wins = losses = pending = 0
    underdog = favorite = even = 0
    net = 0.0
    win_payouts = []
    sizes = []
    last_secs = []   # (we don't have tx time; placeholder)
    rows = []
    for ep in be:
        b = bets[ep]
        rd = rounds.get(ep)
        if not rd:
            continue
        side = "UP" if b["position"] == 0 else "DOWN"
        amt = b["amount"]
        sizes.append(amt)
        if not (rd["oracle"] and rd["lock"] > 0 and rd["close"] > 0):
            pending += 1
            continue
        total = rd["total"] or (rd["bull"] + rd["bear"])
        my_side_pool = rd["bull"] if side == "UP" else rd["bear"]
        opp_pool = rd["bear"] if side == "UP" else rd["bull"]
        # underdog = my side has the smaller pool at settle
        if my_side_pool < opp_pool:
            underdog += 1
        elif my_side_pool > opp_pool:
            favorite += 1
        else:
            even += 1
        winner = "UP" if rd["close"] > rd["lock"] else ("DOWN" if rd["close"] < rd["lock"] else "TIE")
        if winner == "TIE":
            continue
        won = (side == winner)
        if won:
            mult = (total * 0.97 / my_side_pool) if my_side_pool > 0 else 1.94
            net += amt * (mult - 1)
            win_payouts.append(mult)
            wins += 1
        else:
            net -= amt
            losses += 1
        rows.append((ep, side, amt, "underdog" if my_side_pool < opp_pool else "fav",
                     won, total, my_side_pool / total if total else 0))

    resolved = wins + losses
    import statistics as st
    print("\n" + "=" * 64)
    print(f"  STRATEGY PROFILE — {addr}")
    print("=" * 64)
    print(f"  Bets analyzed:   {resolved} resolved ({pending} pending)")
    print(f"  Win rate:        {wins/resolved*100:.2f}%  ({wins}W / {losses}L)")
    print(f"  Net P&L (window):{net:+.4f} BNB")
    print(f"  Side selection:  {underdog} underdog / {favorite} favorite / {even} even")
    print(f"     -> {underdog/max(underdog+favorite,1)*100:.0f}% of bets on the UNDERDOG (minority) side")
    if win_payouts:
        print(f"  Avg payout on wins: {st.mean(win_payouts):.3f}x  (median {st.median(win_payouts):.3f}x)")
        be_wr = 1 / st.mean(win_payouts) * 100
        print(f"     -> break-even win rate at that payout: {be_wr:.1f}%  "
              f"(they win {wins/resolved*100:.1f}% => {'PROFITABLE' if wins/resolved*100>be_wr else 'losing'})")
    if sizes:
        print(f"  Bet size: median {st.median(sizes):.4f} BNB, "
              f"min {min(sizes):.4f}, max {max(sizes):.4f}")
    # entry-pool skew: how lopsided was the pool when they were the underdog
    skews = [r[6] for r in rows if r[3] == "underdog"]
    if skews:
        print(f"  When underdog, their side held median {st.median(skews)*100:.0f}% of the final pool "
              f"(=> ~{0.97/ (st.median(skews) or 0.5):.2f}x payout)")
    print("\n  Sample recent bets:")
    for ep, side, amt, kind, won, total, frac in rows[-12:]:
        print(f"    ep {ep}  {side:<4} {amt:.4f} BNB  {kind:<8} pool {total:5.1f}  "
              f"myside {frac*100:4.0f}%  {'WON' if won else 'lost'}")
    print("=" * 64)


if __name__ == "__main__":
    addr = sys.argv[1] if len(sys.argv) > 1 else "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 2500
    end = int(sys.argv[3]) if len(sys.argv) > 3 else None   # scan an older window
    main(addr, n, end)
