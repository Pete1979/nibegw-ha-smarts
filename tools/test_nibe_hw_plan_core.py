"""Unit tests for the hot-water price planner (homeassistant/pyscript/modules/nibe_hw_plan_core.py).

Run: python -m pytest tools/test_nibe_hw_plan_core.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "homeassistant", "pyscript", "modules"))

import nibe_hw_plan_core as core  # noqa: E402

# Real SE4 prices (öre/kWh, hourly) from 2026-12-04: cheap night, morning + afternoon peaks.
SPIKY_DAY = [394, 389, 384, 374, 377, 395, 523, 808, 917, 931, 916, 818,
             768, 828, 877, 961, 1014, 990, 934, 835, 620, 560, 500, 450]


def _holds(labels):
    return [i for i, lab in enumerate(labels) if lab == core.HOLD]


def test_flat_day_never_holds():
    labels = core.plan_hours([300 + (i % 3) * 10 for i in range(24)], min_spread=60)
    assert set(labels) == {core.NEUTRAL}


def test_spiky_day_holds_both_peaks_with_charge_before():
    labels = core.plan_hours(SPIKY_DAY, window_h=6, min_spread=60, max_hold_h=6, min_hold_h=2)
    holds = _holds(labels)
    assert {8, 9, 15, 16}.issubset(holds)
    # cheap night is never held
    assert not [h for h in holds if h < 6]
    # each hold block is preceded by a CHARGE hour
    for i in holds:
        if i > 0 and labels[i - 1] != core.HOLD:
            assert labels[i - 1] == core.CHARGE


def test_long_peak_is_split_to_max_hold():
    prices = [100] * 4 + [900] * 14 + [100] * 6
    labels = core.plan_hours(prices, window_h=8, min_spread=60, max_hold_h=6, min_hold_h=2)
    run = 0
    for lab in labels:
        run = run + 1 if lab == core.HOLD else 0
        assert run <= 6
    assert len(_holds(labels)) >= 10


def test_single_hour_spike_is_not_worth_a_mode_change():
    prices = [300] * 10 + [900] + [300] * 13
    labels = core.plan_hours(prices, min_spread=60, min_hold_h=2)
    assert _holds(labels) == []


def test_label_to_mode():
    assert core.label_to_mode(core.HOLD) == core.MODE_ECONOMY
    assert core.label_to_mode(core.CHARGE) == core.MODE_NORMAL
    assert core.label_to_mode(core.CHARGE, lux_on_charge=True) == core.MODE_LUXURY


def test_guards():
    eco, norm = core.MODE_ECONOMY, core.MODE_NORMAL
    assert core.apply_guards(eco, 41.0, 42, 60, "HEAT", norm) == (norm, "floor")
    assert core.apply_guards(eco, 62.0, 42, 60, "HEAT", norm) == (norm, "legionella")
    # never drop the comfort mode while a hot-water charge is running
    assert core.apply_guards(eco, 47.0, 42, 60, "HOT WATER", norm) == (norm, "charging")
    # raising the mode mid-charge is fine
    assert core.apply_guards(norm, 47.0, 42, 60, "HOT WATER", eco) == (norm, None)
    assert core.apply_guards(eco, 47.0, 42, 60, "HEAT", norm) == (eco, None)
