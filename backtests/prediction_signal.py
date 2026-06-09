"""
PancakeSwap Prediction Signal Bot v1

Reads real-time BNB price from Binance WebSocket.
Detects directional momentum (price movement over N seconds).
When clear direction is found, prints a signal.

The edge: Binance spot pairs update faster than the BSC oracle
that PancakeSwap Prediction uses. If you see BNB moving, you
can bet before the round locks.

Usage:
    pip install websocket-client
    python3 prediction_signal.py
"""

import json
import time
import threading
from collections import deque

# ── Config ────────────────────────────────────────────────────────────────

BINANCE_WS = "wss://stream.binance.com:9443/ws/bnbusdt@trade"

MOMENTUM_WINDOW = 30      # seconds of price history to analyze
MOMENTUM_THRESHOLD = 0.003  # 0.3% move = signal
MIN_CONFIDENCE = 60       # minimum % confidence to print signal
ROUND_SECONDS = 300       # PancakeSwap round is 5 min

# ── State ─────────────────────────────────────────────────────────────────

prices = deque(maxlen=300)  # last 5 min of price data
latest_price = None
earliest_price = None
last_signal_time = 0
first_trade_time = None

def on_message(ws, message):
    global latest_price, earliest_price, first_trade_time

    data = json.loads(message)
    price = float(data["p"])
    timestamp = int(data["T"]) / 1000  # ms to seconds

    if first_trade_time is None:
        first_trade_time = timestamp

    latest_price = price
    prices.append((timestamp, price))

    # Every 5 seconds, check momentum
    if len(prices) >= 10 and timestamp % 5 < 1:
        check_signal(timestamp)

def check_signal(now):
    global last_signal_time

    if len(prices) < 10:
        return

    # Get prices from MOMENTUM_WINDOW ago vs now
    cutoff = now - MOMENTUM_WINDOW
    old_prices = [p for t, p in prices if t < cutoff]
    recent_prices = [p for t, p in prices if t >= cutoff]

    if not old_prices or not recent_prices:
        return

    old_avg = sum(old_prices) / len(old_prices)
    recent_avg = sum(recent_prices) / len(recent_prices)

    pct_change = (recent_avg - old_avg) / old_avg
    abs_change = abs(pct_change)

    if abs_change < MOMENTUM_THRESHOLD:
        return

    # Confidence based on how clean the direction is
    direction = "UP" if pct_change > 0 else "DOWN"
    consistency = sum(1 for p in recent_prices if (p > old_avg) == (pct_change > 0)) / len(recent_prices)
    confidence = int(consistency * min(abs_change / MOMENTUM_THRESHOLD, 1.5) * 100)
    confidence = min(confidence, 95)

    if confidence < MIN_CONFIDENCE:
        return

    # Throttle: one signal per 60 seconds
    if now - last_signal_time < 60:
        return
    last_signal_time = now

    print(f"\n{'='*50}")
    print(f"  SIGNAL: BET {direction} @ {confidence}% confidence")
    print(f"  BNB: ${latest_price:.2f} ({(pct_change*100):+.2f}% in {MOMENTUM_WINDOW}s)")
    print(f"  Consistency: {consistency*100:.0f}% of ticks same direction")
    print(f"{'='*50}\n")

def on_error(ws, error):
    print(f"WS error: {error}")

def on_close(ws, close_status_code, close_msg):
    print(f"WS closed: {close_status_code} - {close_msg}")
    print("Reconnecting in 5s...")
    time.sleep(5)
    start_ws()

def on_open(ws):
    print(f"Connected to Binance. Monitoring BNB/USDT...")
    print(f"Window: {MOMENTUM_WINDOW}s | Threshold: {MOMENTUM_THRESHOLD*100:.1f}%")
    print(f"Waiting for momentum signals...")
    print()

def start_ws():
    import websocket
    ws = websocket.WebSocketApp(
        BINANCE_WS,
        on_message=on_message,
        on_error=on_error,
        on_close=on_close,
        on_open=on_open
    )
    ws.run_forever()

if __name__ == "__main__":
    print("PancakeSwap Prediction Signal Bot v1")
    print("Watching BNB/USDT for directional momentum")
    print("Press Ctrl+C to stop\n")
    start_ws()
