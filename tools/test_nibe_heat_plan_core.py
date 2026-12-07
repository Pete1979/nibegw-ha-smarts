"""Unit tests for the space-heating price planner (pyscript/modules/nibe_heat_plan_core.py).

Run: python -m pytest tools/test_nibe_heat_plan_core.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "homeassistant", "pyscript", "modules"))

import nibe_heat_plan_core as core  # noqa: E402

# Real SE4 prices (öre/kWh) 2026-12-04: ~390 at night, 800-1030 during the day.
SPIKY_DAY = [394, 389, 384, 374, 377, 395, 523, 808, 917, 931, 916, 818,
             768, 828, 877, 961, 1014, 990, 934, 835, 620, 560, 500, 450]


def test_flat_day_does_nothing():
    labels = core.plan_hours([300 + (i % 3) * 10 for i in range(24)])
    assert set(labels) == {core.NEUTRAL}


def test_preheats_right_before_the_morning_peak():
    labels = core.plan_hours(SPIKY_DAY)
    assert labels[8] == core.HOLD
    first_hold = labels.index(core.HOLD)
    pre = [i for i, lab in enumerate(labels) if lab == core.PREHEAT and i < first_hold]
    # contiguous, ends right before the hold, at most 3 h
    assert pre and pre[-1] == first_hold - 1 and len(pre) <= 3
    assert pre == list(range(pre[0], first_hold))


def test_morning_peak_hour_is_held_not_boosted():
    # the old relative classifier called 07:00 (8.24 SEK) "CHEAP" and boosted the curve
    labels = core.plan_hours(SPIKY_DAY)
    assert labels[7] == core.HOLD
    # every pre-heat hour is >= min_spread cheaper than the hold block it feeds
    i = 0
    while i < len(labels):
        if labels[i] == core.PREHEAT:
            j = i
            while labels[j] == core.PREHEAT:
                j += 1
            k = j
            while k < len(labels) and labels[k] == core.HOLD:
                k += 1
            mean = sum(SPIKY_DAY[j:k]) / (k - j)
            assert all([SPIKY_DAY[x] <= mean - 60 for x in range(i, j)])
            i = k
        else:
            i += 1


def test_no_preheat_without_real_spread():
    # hours before the peak are barely cheaper than the peak -> cut only, no pre-heat
    prices = [300] * 6 + [440, 450, 450] + [700] * 4 + [300] * 11
    labels = core.plan_hours(prices, min_spread=60)
    assert core.HOLD in labels
    assert labels[8] == core.PREHEAT  # 450 vs hold mean 700 -> worth it
    prices2 = [300] * 6 + [660, 670, 680] + [700] * 4 + [300] * 11
    assert core.PREHEAT not in core.plan_hours(prices2, min_spread=60)[6:9]


def test_heat_action():
    assert core.heat_action(core.PREHEAT, 22.0, 21.5) == (0.6, 2.0, None)
    assert core.heat_action(core.NEUTRAL, 22.0, 21.5) == (0.0, 0.0, None)
    assert core.heat_action(core.HOLD, 22.0, 21.5) == (0.0, -3.0, None)
    # never cut below setpoint - floor
    assert core.heat_action(core.HOLD, 21.2, 21.5) == (0.0, 0.0, "comfort")
