"""
Run the destruction battery on a named H1 rule.

    python3 -m research.destroy_cli streak3_fade NEAR
    python3 -m research.destroy_cli prior_crowd65_follow STRICT
"""
import sys

from research.common import load_rounds
from research.destroy import destroy
from research.h1_sweep import build_battery


def main():
    name = sys.argv[1]
    mode = (sys.argv[2] if len(sys.argv) > 2 else "NEAR").upper()
    L = 1 if mode == "NEAR" else 2
    rounds = load_rounds()
    fn = dict(build_battery()).get(name)
    if not fn:
        print(f"unknown rule {name}; options:")
        for n, _ in build_battery():
            print(" ", n)
        return
    destroy(rounds, fn(rounds, L), label=f"{name} {mode}")


if __name__ == "__main__":
    main()
