"""Offline unit tests for the strategy math and calendar (no network)."""

import math
from datetime import datetime, timezone

import bot


def test_sessions_match_race_calendar():
    assert len(bot.SESSIONS) == 5
    assert bot.SESSIONS[0][0] == datetime(2026, 12, 23, 14, 30, tzinfo=timezone.utc)
    # Christmas Eve early close: 13:00 New York = 18:00 UTC.
    assert bot.SESSIONS[1][1] == datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)
    assert bot.SESSIONS[-1][1] == datetime(2026, 12, 30, 21, 0, tzinfo=timezone.utc)
    assert bot.RACE_END == datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)


def test_final_session_flattens_before_close():
    close = bot.SESSIONS[-1][1]
    from datetime import timedelta
    assert bot.desired_exposure(close - timedelta(minutes=5), 4, close, 0) == 0.0
    assert bot.desired_exposure(close - timedelta(minutes=20), 4, close, 0) == 0.25
    assert bot.desired_exposure(close - timedelta(minutes=200), 4, close, 0) == \
        bot.EXPOSURE_INTRADAY


def test_long_gap_and_brakes_cut_exposure():
    from datetime import timedelta
    close24 = bot.SESSIONS[1][1]
    assert bot.desired_exposure(close24 - timedelta(minutes=30), 1, close24, 0) == \
        bot.EXPOSURE_LONG_GAP
    open23, close23 = bot.SESSIONS[0]
    mid = open23 + timedelta(hours=2)
    assert bot.desired_exposure(mid, 0, close23, 1) == 0.40
    assert bot.desired_exposure(mid, 0, close23, 2) == 0.15


def test_score_rewards_steady_uptrend_over_chop():
    steady = [100 * (1.002 ** i) for i in range(80)]
    chop = [100 * (1.01 if i % 2 else 0.99) for i in range(80)]
    s_steady, v_steady = bot.score_symbol(steady)
    s_chop, v_chop = bot.score_symbol(chop)
    assert s_steady > s_chop
    assert v_steady < v_chop


def test_mppm_math_sanity():
    # gamma=10 over 5 splits: steady +0.2%/day beats volatile +/-1% days.
    def mppm(rets):
        g = sum((1 + r) ** -9 for r in rets) / len(rets)
        return 252 / -9 * math.log(g)
    assert mppm([0.002] * 5) > 0
    assert mppm([0.012, -0.008, 0.012, -0.008, 0.002]) < mppm([0.002] * 5)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all tests passed")
