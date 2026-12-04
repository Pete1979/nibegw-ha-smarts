"""Price-aware hot-water planner — pure logic (no Home Assistant / pyscript APIs).

Imported by pyscript/nibe_hw_plan.py (pyscript `modules/` dir) and by the unit
tests (test_nibe_hw_plan_core.py). Must stay pyscript-compatible: no generator
expressions.

Idea: the hot-water tank is a small thermal battery. Hot-water use is spread over the
whole day, so holding the comfort mode at ECONOMY through a price peak only
postpones the pump's top-ups to the cheaper hours around the peak (recovery after
it, or a fuller tank before it). Every hour is labelled:

    HOLD     price peak -> ECONOMY (pump only heats if the tank sinks to Economy start)
    CHARGE   hour right before a HOLD block -> NORMAL (or LUXURY if allowed)
    NEUTRAL  everything else -> NORMAL

An hour is a HOLD candidate when it is at least `min_spread` above the cheapest
hour within +/- `window_h` hours (where the shifted energy can be bought instead)
and above the mean of that window (it is genuinely part of a peak). Runs longer
than `max_hold_h` are split at their cheapest hour (the tank cannot bridge long
peaks), runs shorter than `min_hold_h` are dropped (not worth a mode change).
"""

HOLD = "HOLD"
CHARGE = "CHARGE"
NEUTRAL = "NEUTRAL"

MODE_ECONOMY = 0
MODE_NORMAL = 1
MODE_LUXURY = 2


def _candidates(prices, window_h, min_spread):
    n = len(prices)
    out = []
    for i in range(n):
        lo = max(0, i - window_h)
        hi = min(n, i + window_h + 1)
        win = prices[lo:hi]
        others = prices[lo:i] + prices[i + 1:hi]
        if not others:
            out.append(False)
            continue
        cheapest = min(others)
        mean = sum(win) / len(win)
        out.append(prices[i] - cheapest >= min_spread and prices[i] > mean)
    return out


def _runs(flags):
    """[(start, end_exclusive)] of consecutive True values."""
    runs = []
    start = None
    for i in range(len(flags)):
        if flags[i] and start is None:
            start = i
        elif not flags[i] and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(flags)))
    return runs


def _split_long(prices, flags, max_hold_h):
    """Break HOLD runs longer than max_hold_h at their cheapest hour in reach."""
    changed = True
    while changed:
        changed = False
        for start, end in _runs(flags):
            if end - start <= max_hold_h:
                continue
            # Break somewhere in [start+1, start+max_hold_h] so the left part never exceeds
            # max_hold_h and every split makes progress. Ties -> latest hour (longest left block).
            best = start + 1
            for k in range(start + 1, min(end - 1, start + max_hold_h) + 1):
                if prices[k] <= prices[best]:
                    best = k
            flags[best] = False
            changed = True
            break
    return flags


def plan_hours(prices, window_h=6, min_spread=60.0, max_hold_h=6, min_hold_h=2):
    """Label each hourly price (any unit, same as min_spread) HOLD/CHARGE/NEUTRAL."""
    n = len(prices)
    if n == 0:
        return []
    flags = _candidates(prices, int(window_h), float(min_spread))
    flags = _split_long(prices, flags, max(1, int(max_hold_h)))
    for start, end in _runs(flags):
        if end - start < int(min_hold_h):
            for k in range(start, end):
                flags[k] = False
    labels = []
    for i in range(n):
        labels.append(HOLD if flags[i] else NEUTRAL)
    for start, _end in _runs(flags):
        if start > 0 and labels[start - 1] == NEUTRAL:
            labels[start - 1] = CHARGE
    return labels


def label_to_mode(label, lux_on_charge=False):
    if label == HOLD:
        return MODE_ECONOMY
    if label == CHARGE and lux_on_charge:
        return MODE_LUXURY
    return MODE_NORMAL


def apply_guards(mode, bt7, floor, legionella_temp, prio, current_mode):
    """Live safety overrides on the planned mode. Returns (mode, guard_reason or None).

    - tank top at/below the floor -> never hold (hot water availability wins)
    - legionella / periodic increase running (BT7 very hot) -> don't interfere
    - a hot-water charge is running -> don't lower the comfort mode mid-charge
      (the pump would see the lower stop temp as reached -> short compressor run)
    """
    if mode == MODE_ECONOMY:
        if bt7 is not None and bt7 <= floor:
            return MODE_NORMAL, "floor"
        if bt7 is not None and bt7 >= legionella_temp:
            return MODE_NORMAL, "legionella"
    if prio == "HOT WATER" and current_mode is not None and mode < current_mode:
        return current_mode, "charging"
    return mode, None
