"""
Last-second UNDERDOG SNIPER — paper-trade test of bot #1's edge, live.

Every round, at ~T-SNIPE_TTL seconds before lock, it reads the pool, bets the
MINORITY (underdog) side on paper, then scores it at the real outcome + the real
final-pool payout. NO real bets, NO private key — pure forward test so you can
measure the edge (with OUR timing) before risking money.

    BSC_RPC_URL=<your fast rpc> python3 -m backtests.underdog_snipe
    options:  --ttl 2.5  --max-share 0.47  --min-share 0.0

Run it for a few hundred rounds. If paper win% × payout clears break-even with a
low p-value, it's worth a tiny live trial; if it hovers at the rake, stand down.
"""
import argparse
import math
import os
import time

import requests

import db

RPC = os.environ.get("BSC_RPC_URL") or "https://bsc.publicnode.com"
HEARTBEAT = os.path.expanduser("~/pancake_bot/.snipe_heartbeat")
PRED = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
SEL_CUR = "0x76671808"
SEL_ROUNDS = "8c65c81f"
FEE = 0.97


def _rpc(method, params):
    try:
        return requests.post(RPC, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                        "params": params}, timeout=8).json().get("result")
    except Exception:
        return None


def current_epoch():
    r = _rpc("eth_call", [{"to": PRED, "data": SEL_CUR}, "latest"])
    return int(r, 16) if r else None


def round_data(ep):
    r = _rpc("eth_call", [{"to": PRED, "data": "0x" + SEL_ROUNDS + f"{ep:064x}"}, "latest"])
    if not r:
        return None
    h = r[2:]
    if len(h) < 14 * 64:
        return None
    def w(i):
        v = int(h[i * 64:(i + 1) * 64], 16)
        return v - (1 << 256) if (i in (4, 5) and v >= (1 << 255)) else v
    return {"lock_ts": w(2), "lock_price": w(4) / 1e8, "close_price": w(5) / 1e8,
            "total": w(8) / 1e18, "bull": w(9) / 1e18, "bear": w(10) / 1e18,
            "oracle": int(h[13 * 64:14 * 64], 16) == 1}


def init_table():
    conn = db.get_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS snipe_paper (
        epoch INTEGER PRIMARY KEY, side TEXT, entry_share REAL, secs_to_lock REAL,
        entry_total REAL, final_share REAL, payout_mult REAL, outcome TEXT,
        won INTEGER, pnl_units REAL, created_at REAL, resolved INTEGER DEFAULT 0)""")
    conn.commit()
    conn.close()


def already(ep):
    conn = db.get_conn()
    r = conn.execute("SELECT 1 FROM snipe_paper WHERE epoch=?", (ep,)).fetchone()
    conn.close()
    return r is not None


def record(ep, side, share, ttl, total):
    conn = db.get_conn()
    conn.execute("INSERT OR IGNORE INTO snipe_paper (epoch,side,entry_share,secs_to_lock,"
                 "entry_total,created_at) VALUES (?,?,?,?,?,?)",
                 (ep, side, share, ttl, total, time.time()))
    conn.commit()
    conn.close()


def unresolved():
    conn = db.get_conn()
    rows = conn.execute("SELECT epoch,side FROM snipe_paper WHERE resolved=0 ORDER BY epoch").fetchall()
    conn.close()
    return [(r[0], r[1]) for r in rows]


def resolve(ep, side, rd):
    total = rd["total"] or (rd["bull"] + rd["bear"])
    if total <= 0:
        return None
    outcome = "UP" if rd["close_price"] > rd["lock_price"] else \
              ("DOWN" if rd["close_price"] < rd["lock_price"] else "TIE")
    if outcome == "TIE":
        won, mult, pnl = 0, 1.0, 0.0
    else:
        won = int(side == outcome)
        my = rd["bull"] if side == "UP" else rd["bear"]
        mult = (total * FEE / my) if my > 0 else 1.94
        pnl = (mult - 1) if won else -1.0
    fin_share = (rd["bull"] if side == "UP" else rd["bear"]) / total
    conn = db.get_conn()
    conn.execute("UPDATE snipe_paper SET final_share=?,payout_mult=?,outcome=?,won=?,"
                 "pnl_units=?,resolved=1 WHERE epoch=?",
                 (fin_share, mult, outcome, won, pnl, ep))
    conn.commit()
    conn.close()
    return outcome, won, mult, pnl


def stats():
    conn = db.get_conn()
    rows = conn.execute("SELECT won,pnl_units,payout_mult FROM snipe_paper WHERE resolved=1 "
                        "AND outcome!='TIE'").fetchall()
    conn.close()
    n = len(rows)
    if not n:
        return None
    w = sum(r[0] for r in rows)
    net = sum(r[1] for r in rows)
    avgmult = sum(r[2] for r in rows) / n
    z = (w - 0.5 * n) / math.sqrt(0.25 * n)
    p = 0.5 * math.erfc(z / math.sqrt(2))
    return {"n": n, "wr": w / n * 100, "roi": net / n * 100, "net": net,
            "avgmult": avgmult, "p": p}


def print_stats(tag=""):
    s = stats()
    if not s:
        print(f"  📊 {tag} no resolved paper bets yet")
        return
    verdict = "🟢 +EV" if s["roi"] > 0 else "🔴 -EV"
    print(f"  📊 {tag} {s['n']} bets | win {s['wr']:.1f}% | avg payout {s['avgmult']:.2f}x | "
          f"ROI/bet {s['roi']:+.2f}% | net {s['net']:+.2f}u | p={s['p']:.3f} {verdict}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ttl", type=float, default=2.5, help="bet at this many secs before lock")
    ap.add_argument("--max-share", type=float, default=0.47, help="only bet minority side below this share")
    ap.add_argument("--min-share", type=float, default=0.0, help="skip ultra-deep dogs below this share")
    args = ap.parse_args()
    init_table()
    print(f"🎯 UNDERDOG SNIPER (PAPER) | rpc={RPC.split('//')[1][:24]}… | "
          f"snipe T-{args.ttl}s | underdog share {args.min_share:.0%}-{args.max_share:.0%}")
    print("   No bets, no key. Ctrl+C to stop.\n")
    print_stats("start:")
    last_status = 0
    while True:
        try:
            try:
                with open(HEARTBEAT, "w") as _hb:
                    _hb.write(str(time.time()))
            except Exception:
                pass
            cur = current_epoch()
            if cur:
                rd = round_data(cur)
                if rd and rd["lock_ts"]:
                    ttl = rd["lock_ts"] - time.time()
                    total = rd["total"]
                    if 0 < ttl <= args.ttl and total > 0 and not already(cur):
                        bull_sh = rd["bull"] / total
                        side = "UP" if rd["bull"] < rd["bear"] else "DOWN"
                        sh = bull_sh if side == "UP" else (1 - bull_sh)
                        if args.min_share <= sh < args.max_share:
                            record(cur, side, sh, ttl, total)
                            pay = total * FEE / (rd["bull"] if side == "UP" else rd["bear"])
                            print(f"  🎯 epoch {cur}  T-{ttl:.1f}s  bet {side} "
                                  f"(underdog {sh*100:.0f}% → pays {pay:.2f}x)  pool {total:.2f} BNB")
                        else:
                            # near-even round — no payout edge, skip
                            record(cur, "SKIP", sh, ttl, total)
            for ep, side in unresolved():
                if side == "SKIP":
                    conn = db.get_conn(); conn.execute("UPDATE snipe_paper SET resolved=1 WHERE epoch=?", (ep,)); conn.commit(); conn.close()
                    continue
                rd2 = round_data(ep)
                if rd2 and rd2["oracle"] and rd2["lock_price"] > 0 and rd2["close_price"] > 0:
                    res = resolve(ep, side, rd2)
                    if res:
                        o, won, mult, pnl = res
                        print(f"  {'✅ WON ' if won else '❌ lost'} epoch {ep}: {side} → {o} "
                              f"@ {mult:.2f}x  ({pnl:+.2f}u)")
                        print_stats("→")
            if time.time() - last_status > 120:
                print_stats("status:")
                last_status = time.time()
            time.sleep(0.4)   # fast poll so the tight pre-lock window is never missed
        except KeyboardInterrupt:
            print("\n  ⏹️  Stopped.")
            print_stats("final:")
            break
        except Exception as e:
            print(f"  ⚠️  {e}")
            time.sleep(2)


if __name__ == "__main__":
    main()
