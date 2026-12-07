"""Price-aware space-heating planner — pure logic (no Home Assistant / pyscript APIs).

Imported by pyscript/nibe_heat_plan.py and by test_nibe_heat_plan_core.py.
pyscript-compatible: no generator expressions.

The house is a thermal battery (it cools ~0.15 °C/h with the heat off at ~+5 °C
outside), so heating can be moved a few hours: raise the indoor target and heat
in the cheaper hours right before a price peak (PREHEAT), then cut the heat curve
during the peak (HOLD) and let the house coast on the stored heat.

Peaks are found exactly like the hot-water planner (absolute spread in öre/cents
vs the cheapest hour within +/- window_h, above the window mean, max/min hold
length), so a 8 SEK hour on an 8-10 SEK day is never called "cheap".

PREHEAT = up to preheat_h hours directly before each HOLD block (contiguous, the
heat has to be stored just before it is needed) that are at least min_spread
cheaper than the block's mean price.
"""

import nibe_hw_plan_core as hwcore

HOLD = "HOLD"
PREHEAT = "PREHEAT"
NEUTRAL = "NEUTRAL"


def plan_hours(prices, window_h=6, min_spread=60.0, max_hold_h=6, min_hold_h=2, preheat_h=3):
    n = len(prices)
    if n == 0:
        return []
    hw = hwcore.plan_hours(prices, window_h, min_spread, max_hold_h, min_hold_h)
    labels = []
    for i in range(n):
        labels.append(HOLD if hw[i] == hwcore.HOLD else NEUTRAL)
    for start, end in hwcore._runs([lab == HOLD for lab in labels]):
        block = prices[start:end]
        limit = sum(block) / len(block) - float(min_spread)
        k = start - 1
        while k >= 0 and start - k <= int(preheat_h) and labels[k] == NEUTRAL:
            if prices[k] > limit:
                break
            labels[k] = PREHEAT
            k -= 1
    return labels


def heat_action(label, room, setpoint, preheat_shift=0.6, preheat_offset=2.0,
                hold_offset=-3.0, hold_floor=0.3):
    """-> (target_shift °C, curve_offset °C, guard or None) for the current hour.

    HOLD never lets the price cut push the house below setpoint - hold_floor:
    at/under that the cut is dropped and the indoor compensation heats as usual.
    """
    if label == PREHEAT:
        return preheat_shift, preheat_offset, None
    if label == HOLD:
        if room is not None and room <= setpoint - hold_floor:
            return 0.0, 0.0, "comfort"
        return 0.0, hold_offset, None
    return 0.0, 0.0, None
