"""
Crack bot #1's SELECTION signal.

The pool-share band alone is -EV, so bot #1's edge is in WHICH underdogs it picks.
This pulls bot #1's own bet events (exact block = timing), reconstructs the pool
AT THE MOMENT it bet (its entry, not the final), and looks for what separates its
wins from losses: bet timing, entry share, whether money followed it, etc.

    python3 -m backtests.crack_bot1 [hours_back]   (default ~22h, archive limit)
"""
import sys
import statistics as st
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

RPC = "https://bsc.rpc.blxrbdn.com"           # deepest free archive log node
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
BULL = "0x438122d8cff518d18388099a5181f0d17a12b4f1b55faedf6e4a6acee0060c12"
BEAR = "0x0d8c1fe3e67ab767116a81f122b83c2557a8c2564019cb7c4f83de1aeb1f1f0d"
SEL_ROUNDS = "8c65c81f"
BOT = "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
FEE = 0.97


def rpc(method, params):
    return requests.post(RPC, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                    "params": params}, timeout=25).json()


def blocknumber():
    return int(rpc("eth_blockNumber", [])["result"], 16)


def get_round(ep):
    data = "0x" + SEL_ROUNDS + f"{ep:064x}"
    r = rpc("eth_call", [{"to": PRED, "data": data}, "latest"])
    h = r.get("result", "")[2:]
    if len(h) < 14 * 64:
        return None
    def w(i):
        v = int(h[i * 64:(i + 1) * 64], 16)
        return v - (1 << 256) if (i in (4, 5) and v >= (1 << 255)) else v
    lock, close = w(4) / 1e8, w(5) / 1e8
    if not (int(h[13 * 64:14 * 64], 16) and lock > 0 and close > 0):
        return None
    return {"lock_ts": w(2), "final_bull": w(9) / 1e18, "final_bear": w(10) / 1e18,
            "lock": lock, "close": close,
            "outcome": "UP" if close > lock else ("DOWN" if close < lock else "TIE")}


def get_logs(topics, b0, b1):
    r = rpc("eth_getLogs", [{"address": PRED, "fromBlock": hex(b0),
                             "toBlock": hex(b1), "topics": topics}])
    return r.get("result", []) if "result" in r else None


def bot_bets(b0, b1):
    bot_topic = "0x" + BOT[2:].rjust(64, "0")
    out = []
    for topic, side in ((BULL, "UP"), (BEAR, "DOWN")):
        for s in range(b0, b1, 8000):
            logs = get_logs([topic, bot_topic], s, min(s + 7999, b1))
            if logs is None:
                continue
            for l in logs:
                out.append({"block": int(l["blockNumber"], 16), "side": side,
                            "epoch": int(l["topics"][2], 16),
                            "amount": int(l["data"], 16) / 1e18})
    return out


def entry_pool(ep, lo_block, entry_block):
    """Bull/bear pool summed over bets in (lo_block, entry_block] for this epoch."""
    ep_topic = "0x" + f"{ep:064x}"
    bull = bear = 0.0
    for topic, side in ((BULL, "UP"), (BEAR, "DOWN")):
        logs = get_logs([topic, None, ep_topic], lo_block, entry_block)
        if logs is None:
            return None
        for l in logs:
            amt = int(l["data"], 16) / 1e18
            if side == "UP":
                bull += amt
            else:
                bear += amt
    return bull, bear


def main(hours):
    nowblk = blocknumber()
    t_now = int(rpc("eth_getBlockByNumber", [hex(nowblk), False])["result"]["timestamp"], 16)
    t_old = int(rpc("eth_getBlockByNumber", [hex(nowblk - 8000), False])["result"]["timestamp"], 16)
    bt = (t_now - t_old) / 8000.0
    span_blocks = int(hours * 3600 / bt)
    print(f"block time {bt:.3f}s | scanning bot #1 bets over last {hours}h "
          f"(~{span_blocks} blocks)...")

    bets = bot_bets(nowblk - span_blocks, nowblk)
    bets = [b for b in bets if b["epoch"] < nowblk]   # sanity
    print(f"  found {len(bets)} bot #1 bets — reconstructing entry conditions...")

    rows = []
    def work(b):
        rd = get_round(b["epoch"])
        if not rd or rd["outcome"] == "TIE":
            return None
        lock_block = nowblk - int((t_now - rd["lock_ts"]) / bt)
        ep = entry_pool(b["epoch"], lock_block - int(340 / bt), b["block"])
        if ep is None:
            return None
        ent_bull, ent_bear = ep
        ent_tot = ent_bull + ent_bear
        if ent_tot <= 0:
            return None
        my_ent = (ent_bull if b["side"] == "UP" else ent_bear)
        fin_tot = rd["final_bull"] + rd["final_bear"]
        my_fin = (rd["final_bull"] if b["side"] == "UP" else rd["final_bear"])
        secs = (lock_block - b["block"]) * bt
        won = (b["side"] == rd["outcome"])
        win_pool = my_fin
        mult = (fin_tot * FEE / win_pool) if win_pool > 0 else 1.94
        return {"epoch": b["epoch"], "side": b["side"], "amount": b["amount"],
                "secs": secs, "ent_share": my_ent / ent_tot, "ent_total": ent_tot,
                "fin_share": my_fin / fin_tot, "won": won, "mult": mult,
                "drift": (my_fin / fin_tot) - (my_ent / ent_tot)}
    with ThreadPoolExecutor(max_workers=3) as p:
        for r in p.map(work, bets):
            if r:
                rows.append(r)

    if len(rows) < 10:
        print(f"  only {len(rows)} usable — try more hours"); return
    N = len(rows)
    wins = sum(r["won"] for r in rows)

    print("\n" + "=" * 70)
    print(f"  WHAT BOT #1 ACTUALLY DOES — {N} bets reconstructed at ENTRY")
    print("=" * 70)
    print(f"  Win rate: {wins/N*100:.1f}%  | DOWN bets: {sum(r['side']=='DOWN' for r in rows)}/{N}")
    print(f"\n  ── TIMING (when it bets, seconds before lock) ──")
    secs = sorted(r["secs"] for r in rows)
    print(f"  median {st.median(secs):.1f}s before lock | range {secs[0]:.0f}-{secs[-1]:.0f}s")
    for lo, hi, lab in [(0, 3, "≤3s (last-second)"), (3, 8, "3-8s"), (8, 30, "8-30s"), (30, 9999, ">30s (early)")]:
        g = [r for r in rows if lo <= r["secs"] < hi]
        if g:
            print(f"    {lab:<20} {len(g):>3} bets  win {sum(x['won'] for x in g)/len(g)*100:.0f}%")
    print(f"\n  ── ENTRY POOL (what it saw when betting) ──")
    es = [r["ent_share"] for r in rows]
    print(f"  its side's share at entry: median {st.median(es)*100:.0f}% "
          f"(min {min(es)*100:.0f}% max {max(es)*100:.0f}%)")
    minority = sum(1 for r in rows if r["ent_share"] < 0.5)
    print(f"  bet the ENTRY-minority {minority}/{N} ({minority/N*100:.0f}%)")
    print(f"\n  ── DRIFT AFTER IT BET (did money follow it?) ──")
    md = st.median(r["drift"] for r in rows)
    followed = sum(1 for r in rows if r["drift"] > 0.02)
    print(f"  median share change after entry: {md*100:+.1f} pts "
          f"| pool moved TOWARD its side in {followed}/{N} bets")
    print(f"\n  ── EDGE SOURCE: win rate vs ENTRY-implied prob ──")
    impl = st.mean(es)
    print(f"  avg entry share (implied P win): {impl*100:.1f}%  | actual win: {wins/N*100:.1f}%"
          f"  => selection skill {((wins/N)-impl)*100:+.1f} pts")
    # win rate by entry-share band
    print(f"\n  win% by ENTRY share band:")
    for lo, hi in [(0, .35), (.35, .42), (.42, .48), (.48, .52), (.52, 1)]:
        g = [r for r in rows if lo <= r["ent_share"] < hi]
        if g:
            roi = sum((x["mult"] - 1) if x["won"] else -1 for x in g) / len(g) * 100
            print(f"    {int(lo*100)}-{int(hi*100)}%  {len(g):>3} bets  win {sum(x['won'] for x in g)/len(g)*100:>4.0f}%  ROI {roi:+.1f}%")
    print("=" * 70)


if __name__ == "__main__":
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 22
    main(hours)
