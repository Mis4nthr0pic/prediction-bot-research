import os
import stat
import sys

# Contract addresses
PREDICTION_V2 = "0x18B2A687610328590Bc8F2e5fEdDe3b582A49cdA"
CHAINDATA_RPC = "https://bsc-dataseed.binance.org/"

# Minimum ABI for prediction contract
PREDICTION_ABI = [
    {
        "inputs": [{"internalType": "uint256", "name": "epoch", "type": "uint256"}],
        "name": "claim",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function"
    },
    {
        "inputs": [],
        "name": "currentEpoch",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function"
    },
    {
        # NOTE: the deployed PancakePredictionV2 exposes round data via
        # rounds(epoch), NOT epochs(epoch). Verified against the live contract
        # bytecode (selector 8c65c81f). The struct has a LEADING `epoch` field,
        # so every subsequent index is shifted +1 vs. older ABIs.
        "inputs": [{"internalType": "uint256", "name": "epoch", "type": "uint256"}],
        "name": "rounds",
        "outputs": [
            {"internalType": "uint256", "name": "epoch", "type": "uint256"},
            {"internalType": "uint256", "name": "startTimestamp", "type": "uint256"},
            {"internalType": "uint256", "name": "lockTimestamp", "type": "uint256"},
            {"internalType": "uint256", "name": "closeTimestamp", "type": "uint256"},
            {"internalType": "int256", "name": "lockPrice", "type": "int256"},
            {"internalType": "int256", "name": "closePrice", "type": "int256"},
            {"internalType": "uint256", "name": "lockOracleId", "type": "uint256"},
            {"internalType": "uint256", "name": "closeOracleId", "type": "uint256"},
            {"internalType": "uint256", "name": "totalAmount", "type": "uint256"},
            {"internalType": "uint256", "name": "bullAmount", "type": "uint256"},
            {"internalType": "uint256", "name": "bearAmount", "type": "uint256"},
            {"internalType": "uint256", "name": "rewardBaseCalAmount", "type": "uint256"},
            {"internalType": "uint256", "name": "rewardAmount", "type": "uint256"},
            {"internalType": "bool", "name": "oracleCalled", "type": "bool"}
        ],
        "stateMutability": "view",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "epoch", "type": "uint256"},
            {"internalType": "address", "name": "user", "type": "address"}
        ],
        "name": "claimable",
        "outputs": [{"internalType": "bool", "name": "", "type": "bool"}],
        "stateMutability": "view",
        "type": "function"
    },
    {
        "inputs": [],
        "name": "treasuryFee",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "epoch", "type": "uint256"}
        ],
        "name": "betBear",
        "outputs": [],
        "stateMutability": "payable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "epoch", "type": "uint256"}
        ],
        "name": "betBull",
        "outputs": [],
        "stateMutability": "payable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256[]", "name": "epochs", "type": "uint256[]"}
        ],
        "name": "claim",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "epoch", "type": "uint256"},
            {"internalType": "address", "name": "user", "type": "address"}
        ],
        "name": "ledger",
        "outputs": [
            {"internalType": "enum PancakePredictionV2.Position", "name": "position", "type": "uint8"},
            {"internalType": "uint256", "name": "amount", "type": "uint256"},
            {"internalType": "bool", "name": "claimed", "type": "bool"}
        ],
        "stateMutability": "view",
        "type": "function"
    }
]

# Bet sizing tiers: (min_bankroll, max_bankroll, bet_amount)
BET_TIERS = [
    (0.0, 0.07, 0.002),
    (0.07, 0.15, 0.003),
    (0.15, 0.5, 0.005),
    (0.5, 2.0, 0.01),
    (2.0, 999.0, 0.02),
]

# Momentum thresholds
MOMENTUM_WINDOW = 4  # minutes to compare
MOMENTUM_THRESHOLD = 0.010  # % move needed for signal
# Minimum blended (momentum⊕order-book) confidence required to act. Confidence
# is now calibrated to move size (signals.py) rather than a constant ~0.96, so
# this gate is a real filter — kept moderate so it rejects low-conviction /
# order-book-contradicted signals without blocking all trading.
MIN_CONFIDENCE = 0.60

# ── Order-book pressure (Binance depth) ────────────────────────
# Top-N levels used for bid/ask imbalance, and how heavily OB pressure
# is blended into the momentum signal:  momentum*0.7 + ob_pressure*0.3
OB_DEPTH_LEVELS = 10
OB_BLEND_MOMENTUM = 0.7
OB_BLEND_PRESSURE = 0.3

# ── Whale-bet monitor ──────────────────────────────────────────
# If one side of the on-chain pool dominates by >= this fraction we
# bias AGAINST it (whales are frequently wrong / late).
WHALE_DOMINANCE_THRESHOLD = 0.60
WHALE_VETO_THRESHOLD = 0.75   # above this, veto a same-side signal outright

# ── Strategy evaluator ─────────────────────────────────────────
# Each strategy needs this many resolved rounds before auto-selection
# of the best performer kicks in.
STRATEGY_MIN_ROUNDS = 15
# Mean-reversion: bet AGAINST any 5-min move larger than this (%).
MEAN_REVERSION_THRESHOLD = 0.5
# Streak reversal: after N consecutive same-direction rounds, bet the opposite.
STREAK_REVERSAL_LENGTH = 2     # N=2 — 53.6% WR, best variant

# Safety settings
MAX_CONSECUTIVE_LOSSES = 8
WINS_TO_BUMP = 10
DAILY_LOSS_LIMIT_PCT = 30
WEEKLY_PROFIT_WITHDRAW_PCT = 50
COOLDOWN_ROUNDS = 2

# Pari-mutuel: PancakeSwap takes a 3% treasury fee, so a perfectly
# even pool pays ~1.94x. Used as a fallback when the live pool split
# is unknown (e.g. simulation / pre-lock).
DEFAULT_PAYOUT_MULTIPLIER = 1.94

# Max bet
MAX_BET_BNB = 0.1
# Contract hard minimum bet (PancakePredictionV2 minBetAmount = 0.001 BNB).
# Bets below this REVERT on-chain and only burn gas, so refuse them.
MIN_BET_BNB = 0.001

def _assert_secure_perms(path: str):
    """Refuse to read a secret file that any group/other user can read.

    A private key that controls real funds must never sit in a world- or
    group-readable file. Fail closed (loud) instead of silently loading it.
    """
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return  # file doesn't exist — caller handles "not found"
    if mode & 0o077:
        raise PermissionError(
            f"Refusing to read secret from {path}: file mode is "
            f"{stat.filemode(mode)} (group/other readable). "
            f"Run:  chmod 600 {path}"
        )


def get_env_or_die(key):
    """Resolve a secret from the process env, falling back to a 600-only file.

    Resolution order:
      1. process environment (recommended: export or a 600 ./.env via dotenv)
      2. ~/.hermes/.env — but ONLY if it is not group/other readable
    """
    val = os.environ.get(key) or os.getenv(key, "")
    if not val:
        fallback = os.path.expanduser("~/.hermes/.env")
        _assert_secure_perms(fallback)  # raises if world/group-readable
        try:
            with open(fallback) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith(key + "="):
                        val = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
        except FileNotFoundError:
            pass
    if not val:
        raise ValueError(
            f"{key} not found in environment or a secure (600) ~/.hermes/.env"
        )
    return val
