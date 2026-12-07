"""Nibe space-heating price planner — runtime (pyscript).

Labels the Nordpool hours (today + tomorrow, via sensor.nibe_spot_price -> `source`) with modules/nibe_heat_plan_core.py:
PREHEAT right before a price peak, HOLD during it, NEUTRAL otherwise, and publishes

    sensor.nibe_heat_plan_shift    °C added to the indoor target (PREHEAT: store heat)
    sensor.nibe_heat_plan_offset   °C heat-curve offset (replaces the per-level price
                                   offset in sensor.nibe_total_heat_offset)
        attrs: label, guard, room, schedule (next 24 h), next_hold, next_preheat

sensor.nibe_heat_target (indoor package) = nibe_setpoint + shift drives the indoor
compensation, the overshoot stop and the degree-minute reset, so pre-heating is no
longer cancelled by them. Inert (0/0) while input_boolean.nibe_heat_plan_enable is off.
"""

from datetime import datetime

import nibe_heat_plan_core as core

SPOT = "sensor.nibe_spot_price"  # site alias (nibe_site.yaml); attribute `source` = Nordpool sensor
ROOM = "sensor.nibe_room_temp"
SETPOINT = "input_number.nibe_setpoint"


def _num(entity, default):
    try:
        return float(state.get(entity))
    except Exception:  # missing/unknown entity raises in pyscript
        return default


def _on(entity):
    try:
        return state.get(entity) == "on"
    except Exception:
        return False


@time_trigger("startup", "cron(*/5 * * * *)")
def nibe_heat_plan_update(**kwargs):
    try:
        _run()
        state.set("sensor.nibe_heat_plan_debug", "ok", {"message": ""})
    except Exception as exc:
        log.error(f"nibe_heat_plan failed: {exc}")
        state.set("sensor.nibe_heat_plan_debug", "error", {"message": str(exc)})


def _hourly(raw):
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


def _publish(shift, offset, attrs):
    state.set("sensor.nibe_heat_plan_shift", shift,
              dict(attrs, friendly_name="Nibe heat plan target shift",
                   unit_of_measurement="°C", icon="mdi:home-thermometer-outline"))
    state.set("sensor.nibe_heat_plan_offset", offset,
              dict(attrs, friendly_name="Nibe heat plan curve offset",
                   unit_of_measurement="°C", icon="mdi:radiator"))


def _run():
    room = _num(ROOM, None)
    sp = _num(SETPOINT, 21.5)
    if not _on("input_boolean.nibe_heat_plan_enable"):
        _publish(0.0, 0.0, {"label": "DISABLED", "guard": None, "room": room,
                            "schedule": [], "next_hold": None, "next_preheat": None})
        return
    try:
        source = (state.getattr(SPOT) or {}).get("source")
        attrs = (state.getattr(source) or {}) if source else {}
    except Exception:
        attrs = {}
    raw = list(attrs.get("raw_today") or []) + list(attrs.get("raw_tomorrow") or [])
    pts = _hourly(raw)
    now = datetime.now().astimezone()
    cur_i = None
    for i in range(len(pts)):
        if pts[i][0] <= now:
            cur_i = i
    if cur_i is None or (now - pts[cur_i][0]).total_seconds() >= 3600:
        _publish(0.0, 0.0, {"label": "NO_PRICES", "guard": "no prices", "room": room,
                            "schedule": [], "next_hold": None, "next_preheat": None})
        return

    labels = core.plan_hours(
        [p for _, p in pts],
        window_h=_num("input_number.nibe_heat_plan_window", 6),
        min_spread=_num("input_number.nibe_heat_plan_min_spread", 60),
        max_hold_h=_num("input_number.nibe_heat_plan_max_hold", 6),
        min_hold_h=_num("input_number.nibe_heat_plan_min_hold", 2),
        preheat_h=_num("input_number.nibe_heat_plan_preheat_hours", 3),
    )
    label = labels[cur_i]
    shift, offset, guard = core.heat_action(
        label, room, sp,
        preheat_shift=_num("input_number.nibe_heat_plan_preheat_shift", 0.6),
        preheat_offset=_num("input_number.nibe_heat_plan_preheat_offset", 2),
        hold_offset=_num("input_number.nibe_heat_plan_hold_offset", -3),
        hold_floor=_num("input_number.nibe_heat_plan_hold_floor", 0.3),
    )
    schedule = []
    nxt = {core.HOLD: None, core.PREHEAT: None}
    for i in range(cur_i, min(len(pts), cur_i + 24)):
        hh = pts[i][0].strftime("%a %H:%M")
        schedule.append([hh, labels[i], round(pts[i][1])])
        if i > cur_i and labels[i] in nxt and nxt[labels[i]] is None:
            nxt[labels[i]] = hh
    _publish(shift, offset, {"label": label, "guard": guard, "room": room,
                             "price_ore": round(pts[cur_i][1], 1), "schedule": schedule,
                             "next_hold": nxt[core.HOLD], "next_preheat": nxt[core.PREHEAT]})
