"""Unit tests + Monte Carlo sizing check. Run: python3 -m pytest tests/ -q
(or plain python3 tests/test_strategy.py, no third-party packages)."""

import math
import os
import random
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))
import strategy as st  # noqa: E402
from bind import bind_nonce  # noqa: E402

RACE_END = 1798937220.0  # 2027-01-02T23:47:00Z


def cand(sym, bid, ask, ends=RACE_END - 86400, vol=100000.0):
    return st.Candidate(symbol=sym, bid=bid, ask=ask, ends_at=ends, volume24=vol)


def test_mppm_flat_is_par():
    assert abs(st.mppm([0.0] * 8)) < 1e-12


def test_mppm_left_tail_costs_more_than_right_tail_pays():
    down = st.mppm([-0.02] + [0.0] * 7)
    up = st.mppm([0.02] + [0.0] * 7)
    assert down < -0.9 and 0.7 < up < 0.9 and abs(down) > up


def test_mppm_ruin_floor():
    assert st.mppm([-1.0] + [0.0] * 7) == -100.0


def test_eligibility_band():
    assert st.eligible(cand("A_NO.POLYMARKET", 0.949, 0.951))
    assert not st.eligible(cand("B_NO.POLYMARKET", 0.997, 0.999))  # no upside left
    assert not st.eligible(cand("C_NO.POLYMARKET", 0.60, 0.61))    # coin-flip variance
    assert not st.eligible(cand("D_NO.POLYMARKET", 0.90, 0.93))    # spread too wide


def test_plan_respects_caps_and_one_side():
    cands = [cand(f"M{i}_NO.POLYMARKET", 0.90, 0.905) for i in range(40)]
    plan = st.plan_buys(cands, {}, 100_000.0, RACE_END)
    assert len(plan) <= st.MAX_POSITIONS
    assert sum(n for _, n in plan) <= st.TOTAL_CAP * 100_000 + 1e-6
    assert all(n <= st.PER_MARKET_CAP * 100_000 + 1e-6 for _, n in plan)
    # already holding most of the cap leaves almost no room
    plan2 = st.plan_buys(cands, {"HELD_NO.POLYMARKET": 39_000.0}, 100_000.0, RACE_END)
    assert sum(n for _, n in plan2) <= 1_000 + 1e-6


def test_theme_cap():
    cands = [cand(f"CUBA_EVENT_{i}_NO.POLYMARKET", 0.90, 0.905) for i in range(6)]
    plan = st.plan_buys(cands, {}, 100_000.0, RACE_END)
    assert sum(n for _, n in plan) <= st.THEME_CAP * 100_000 + 1e-6


def test_exit_rules():
    assert st.exit_reason(0.995, 0.991) == "take-profit"
    assert st.exit_reason(0.65, 0.64) == "cut-loss"
    assert st.exit_reason(0.93, 0.925) is None


def test_bind_nonce_shape():
    nonce = bind_nonce("predicted-predictions-week-01", "acct", "agt_x")
    assert len(nonce) == 44 and nonce.startswith("mf1:")
    assert all(c in "abcdefghijklmnopqrstuvwxyz234567" for c in nonce[4:])


def simulate(margin: float, total_cap: float, trials: int = 4000, seed: int = 7) -> float:
    """Mean MPPM of 20 favourites at p=0.93 resolving inside the window.

    Each position is total_cap/20 of equity; true probability is
    p + margin. Resolution lands on a random one of the 8 splits;
    other days are flat (marks ignored, which is conservative for
    variance but also ignores convergence drift).
    """
    rng = random.Random(seed)
    p, n = 0.93, 20
    f = total_cap / n
    scores = []
    for _ in range(trials):
        daily = [0.0] * 8
        for _ in range(n):
            day = rng.randrange(8)
            if rng.random() < p + margin:
                daily[day] += f * (1 - p) / p
            else:
                daily[day] -= f
        scores.append(st.mppm(daily))
    return sum(scores) / len(scores)


def test_sizing_simulation():
    # Fair prices (margin 0): the chosen cap must stay near par, and a
    # 3x larger book must score clearly worse -- variance tax is real.
    fair = simulate(0.0, st.TOTAL_CAP)
    fair_big = simulate(0.0, 1.2)
    assert fair > -0.35, fair
    assert fair_big < fair - 0.5, (fair, fair_big)
    # A 1c calibration margin at the chosen cap beats par.
    edge = simulate(0.01, st.TOTAL_CAP)
    assert edge > 0.0, edge
    print(f"sim MPPM fair={fair:.3f} fair_big={fair_big:.3f} margin1c={edge:.3f}")


def test_entrypoint_byte_identical():
    root = os.path.join(os.path.dirname(__file__), "..")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, MAKEFUN_OUTPUT_DIR=tmp)
        outs = []
        for _ in range(2):
            subprocess.run([sys.executable, os.path.join(root, "main.py")],
                           env=env, check=True, capture_output=True)
            outs.append(open(os.path.join(tmp, "PREDICTED.json"), "rb").read())
        assert outs[0] == outs[1]
        assert outs[0] == open(os.path.join(root, "PREDICTED.json"), "rb").read()


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_") and callable(fn):
            if name == "test_entrypoint_byte_identical" and not os.path.exists(
                os.path.join(os.path.dirname(__file__), "..", "PREDICTED.json")
            ):
                print(f"SKIP {name} (no PREDICTED.json yet)")
                continue
            fn()
            print(f"PASS {name}")
    print("all tests passed")
