"""Nibe hot-water price planner — runtime (pyscript).

Plans the hot-water comfort mode from Nordpool prices (today + tomorrow, read via
sensor.nibe_spot_price -> its `source` attribute) with the pure logic in
modules/nibe_hw_plan_core.py: ECONOMY through price peaks (HOLD),
NORMAL elsewhere, so the pump's hot-water top-ups move to the cheaper hours around
each peak. Publishes:

    sensor.nibe_hw_plan_mode   0=ECONOMY 1=NORMAL 2=LUXURY (after live guards)
        attrs: label, planned_mode, guard, bt7, prio, schedule (next 24 h), next_hold

sensor.nibe_hw_mode_target folds this in (instead of the per-level price HW mode)
while input_boolean.nibe_hw_plan_enable is on; the guarded write automation
(nibe_write_enable + nibe_hw_write_enable + dwell) actuates the pump.
"""

from datetime import datetime

import nibe_hw_plan_core as core

SPOT = "sensor.nibe_spot_price"  # site alias (nibe_site.yaml); attribute `source` = Nordpool sensor
BT7 = "sensor.bt7_hw_top_40013"
PRIO = "sensor.prio_43086"
COMFORT = "select.hot_water_comfort_mode_47041"
MODE_IDX = {"ECONOMY": 0, "NORMAL": 1, "LUXURY": 2}


def _num(entity, default):
    try:
        return float(state.get(entity))
    except Exception:  # missing/unknown entity raises in pyscript
        return default


def _get(entity):
    try:
        return state.get(entity)
    except Exception:
        return None


@time_trigger("startup", "cron(*/5 * * * *)")
@state_trigger("sensor.prio_43086")
def nibe_hw_plan_update(**kwargs):
    try:
        _run()
        state.set("sensor.nibe_hw_plan_debug", "ok", {"message": ""})
    except Exception as exc:
        log.error(f"nibe_hw_plan failed: {exc}")
        state.set("sensor.nibe_hw_plan_debug", "error", {"message": str(exc)})


def _hourly(raw):
    """Nordpool raw slots -> [(hour_start_datetime, price/100 e.g. öre/cents)] averaged per hour."""
    groups = {}
    order = []
    for it in raw or []:
        start = it["start"]
        if isinstance(start, str):
            start = datetime.fromisoformat(start)
        key = start.replace(minute=0, second=0, microsecond=0)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(float(it["value"]) * 100.0)
    order.sort()
    return [(k, sum(groups[k]) / len(groups[k])) for k in order]


def _run():
    try:
        source = (state.getattr(SPOT) or {}).get("source")
        attrs = (state.getattr(source) or {}) if source else {}
    except Exception:
        attrs = {}
    raw = list(attrs.get("raw_today") or []) + list(attrs.get("raw_tomorrow") or [])
    pts = _hourly(raw)
    now = datetime.now().astimezone()
    bt7 = _num(BT7, None)
    prio = _get(PRIO)
    current = MODE_IDX.get(_get(COMFORT))
    base = {"friendly_name": "Nibe HW plan mode", "icon": "mdi:water-boiler-auto",
            "bt7": bt7, "prio": prio}

    cur_i = None
    for i in range(len(pts)):
        if pts[i][0] <= now:
            cur_i = i
    if cur_i is None or (now - pts[cur_i][0]).total_seconds() >= 3600:
        # No current price -> neutral NORMAL, never hold blind.
        state.set("sensor.nibe_hw_plan_mode", core.MODE_NORMAL,
                  dict(base, label="NO_PRICES", planned_mode=core.MODE_NORMAL,
                       guard="no prices", schedule=[], next_hold=None))
        return

    labels = core.plan_hours(
        [p for _, p in pts],
        window_h=_num("input_number.nibe_hw_plan_window", 6),
        min_spread=_num("input_number.nibe_hw_plan_min_spread", 60),
        max_hold_h=_num("input_number.nibe_hw_plan_max_hold", 6),
        min_hold_h=_num("input_number.nibe_hw_plan_min_hold", 2),
    )
    lux = _get("input_boolean.nibe_hw_plan_lux_enable") == "on"
    label = labels[cur_i]
    planned = core.label_to_mode(label, lux)
    mode, guard = core.apply_guards(
        planned, bt7,
        _num("input_number.nibe_hw_plan_floor", 42),
        _num("input_number.nibe_hw_plan_legionella_temp", 54),
        prio, current)

    schedule = []
    next_hold = None
    for i in range(cur_i, min(len(pts), cur_i + 24)):
        hh = pts[i][0].strftime("%a %H:%M")
        schedule.append([hh, labels[i], round(pts[i][1])])
        if next_hold is None and labels[i] == core.HOLD and i > cur_i:
            next_hold = hh
    state.set("sensor.nibe_hw_plan_mode", mode,
              dict(base, label=label, planned_mode=planned, guard=guard,
                   price_ore=round(pts[cur_i][1], 1), schedule=schedule,
                   next_hold=next_hold))
