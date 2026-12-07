# How the smarts work

All features follow the same pattern: **helpers** (on/off switches and tuning values) live
in a package, the **logic** is a template sensor or a pyscript module that only
*publishes sensors*, and the **write package** is the one place that pushes values into
the pump — and only while `input_boolean.nibe_write_enable` is on.

```mermaid
flowchart LR
    indoor["nibe_indoor_offset"] --> total
    price["nibe_price_heat_offset"] --> total
    solar["nibe_solar_heat_offset"] --> total
    total["nibe_total_heat_offset<br/>clamped ±10, −10 on block/overshoot"] -->|write enable| r47011["reg 47011<br/>heat offset S1"]
    phw["nibe_price_hw_mode"] --> hwt
    shw["nibe_solar_hw_mode"] --> hwt
    res["nibe_solar_hw_reserve"] --> hwt
    hwt["nibe_hw_mode_target<br/>max(price, solar), reserve → 0"] -->|write + HW enable + 20 min dwell| r47041["reg 47041<br/>HW comfort mode"]
```

The fan, frequency and hot-water-lux modules write their own registers (fan %, max
compressor frequency, temporary lux), each behind the same master switch.

## Indoor compensation — `nibe_indoor.yaml`

`offset = (setpoint − room) × factor`, clamped to ±10 °C. With factor 2.6, a room 1 °C
too warm lowers the curve by 2.6. Use a room temperature that represents the house — a
mean of several rooms works far better than one sensor.

Overshoot protection:
- **Outdoor block** — outdoor ≥ 15 °C → offset −10 (no space heating in summer).
- **Stop heat** — room ≥ setpoint + 1 °C → offset −10.
- **Degree-minute reset** — room ≥ setpoint + 1 °C and DM < 0 → write DM = 1, so the
  compressor stops chasing heat demand it built up earlier.

## Price control — `nibe_price.yaml` + `pyscript/nibe_price.py`

A port of NibePi's "Lokal AI" — not machine learning but a price-arbitrage classifier:

1. Take today's + tomorrow's prices (hourly, in öre).
2. Find every cheap→expensive pair within the look-ahead window (12 h) whose spread
   beats `min_spread` (35 öre), and pick the most profitable set of non-overlapping pairs.
3. Split the buy hours by median into **VERY_CHEAP / CHEAP**, the sell hours into
   **EXPENSIVE / VERY_EXPENSIVE**; everything else is **NORMAL**.
4. Map the current hour's level to a heat offset (+2/+1/0/−2/−4 °C) and a hot-water
   comfort mode.

**Indoor guard:** an expensive-hour cut is skipped when the room is already more than
1.5 °C below the setpoint.

`tools/price_optimizer.py` is the same classifier as a stand-alone CLI with tests
(`python3 tools/price_optimizer.py --area SE3`, fetches Swedish prices from
elprisetjustnu.se) — handy for tuning without HA.

## Fan regulation — `nibe_fan.yaml` + `pyscript/nibe_fan.py`

Every minute, nudges the exhaust fan % (register 47265) towards a target airflow measured
by BS1: ±5 % when more than 20 m³/h off, ±1 % when 10–20 off. Target by mode (later wins):

| Mode | When | Default target |
|---|---|---|
| normal | always | 202 m³/h |
| low | compressor below 41 Hz | 180 m³/h |
| DM boost | degree minutes below −300 | 250 m³/h |
| CO₂ boost | CO₂ above 1000 ppm | 300 m³/h |

Pauses during defrost (alarm 183) or when the evaporator is ≤ 0 °C.

## Frequency regulation — `nibe_freq.yaml` + `pyscript/nibe_freq.py` (off by default)

At or above a price level, caps the compressor's **max frequency** on an outdoor-temp curve
(linear between two points) instead of only lowering the curve, and can block the immersion
heater. Restores the normal max (120 Hz) when the price drops.

## Hot water — `nibe_hotwater.yaml` + `pyscript/nibe_hotwater.py` (off by default)

- **Auto-lux:** BT6 drops by ≥ X °C within Y minutes (a shower/bath) → *one-time increase*.
- **Priority:** BT7 below a start temperature → *one-time increase* until it's back above
  the stop temperature.

## Heating price planner — `nibe_heatplan.yaml` + `pyscript/nibe_heat_plan.py` (off by default)

Why: on the author's F730 the per-level price control cut heat in expensive hours but
**never pre-heated**. With the room a little above setpoint, the indoor term (factor 2.6)
gave about −2 °C, which cancelled the +2 price boost in cheap hours. The overshoot stop
then fired in cheap night hours. The relative classifier also called an 8 SEK hour "CHEAP"
on a 4→10 SEK day.

The planner (logic in `pyscript/modules/nibe_heat_plan_core.py`, tests in
`tools/test_nibe_heat_plan_core.py`) finds price peaks like the HW planner, then:

| Label | Effect | When |
|---|---|---|
| `HOLD` | curve offset −3 | the peak (≥ 60 öre/cents above the cheapest hour within ± 6 h, above the window mean, 2–6 h) |
| `PREHEAT` | indoor target +0.6 °C and curve +2 | up to 3 h **directly before** a hold, each ≥ 60 öre/cents cheaper than the hold's mean |
| `NEUTRAL` | — | otherwise |

`sensor.nibe_heat_target` (setpoint + shift) feeds the indoor offset, the overshoot stop
and the degree-minute reset, so they no longer undo the pre-heat. A hold is dropped while
the room is ≤ setpoint − 0.3 °C. While enabled, it replaces the per-level price heat
offset (the price level is still published for the solar price gate). A typical house
cools ~0.15 °C/h with the heat off at +5 °C outside, so 0.6 °C of pre-heat bridges a
3–5 h peak.

**Use the median room temperature.** A fireplace room at 30 °C pushed a mean of five
sensors to 24.7 °C, and the overshoot stop cut the heat to the whole house for 9 hours.
A warm upstairs also lifts a mean permanently. See `nibe_site.yaml`.

## HW price planner — `nibe_hotwater.yaml` + `pyscript/nibe_hw_plan.py` (off by default)

Labels every hour of Nordpool today + tomorrow (logic in
`pyscript/modules/nibe_hw_plan_core.py`, tests in `tools/test_nibe_hw_plan_core.py`):

| Label | Comfort mode | When |
|---|---|---|
| `HOLD` | Economy | price ≥ `min_spread` (60 öre/cents) above the cheapest hour within ± `window` (6 h) **and** above that window's mean; holds longer than `max_hold` (6 h) are split at their cheapest hour, holds shorter than `min_hold` (2 h) are dropped |
| `CHARGE` | Normal (Luxury if `nibe_hw_plan_lux_enable`) | the hour before each hold |
| `NEUTRAL` | Normal | everything else |

Economy is a *soft* hold: the pump still heats when the tank reaches the Economy start
temperature, so you never run out of hot water. Guards (attribute `guard` on
`sensor.nibe_hw_plan_mode`): BT7 at/below the floor (42 °C) → Normal; a periodic/legionella
run (BT7 ≥ 54 °C) → don't interfere; **never lower the mode while the pump is charging hot
water** (`prio_43086` = HOT WATER), because the pump would see the lower stop temperature
as reached and stop the compressor early; no current prices → Normal. While
`nibe_hw_plan_enable` is on, the planner replaces the per-level price HW table in
`sensor.nibe_hw_mode_target` (still combined with solar). Writes need `nibe_write_enable` +
`nibe_hw_write_enable` and respect the 60-minute HW-mode dwell.

On the author's F730 (≈5 kWh of hot water a day), a 28-day backtest saved about 9 % of
the hot-water cost (an upper bound). A 180 l tank only buffers a few degrees, so the gain
comes from skipping the top of each peak, not from moving whole days.

## Solar surplus — `nibe_solar.yaml` + `pyscript/nibe_solar.py` (off by default)

Uses net grid power (negative = exporting). When you're exporting, it stores the surplus
as heat instead:

- **Hot water → Luxury** (the tank is a free thermal battery), but only while BT7 is below
  50 °C — see lessons learned.
- **Space heat +4 °C**, stopped once the room is 1 °C above setpoint.

Guards, in order:
- **Hysteresis:** on above 1.0 kW export, off below 0.3 kW, with a 45-min release delay so
  passing clouds don't make it flap.
- **Forecast gate:** only while the solar forecast still expects ≥ 2 kWh today. When the
  day's sun is done it releases right away.
- **Price gate:** at EXPENSIVE+ levels, or when the spot price is above a threshold, it
  stands down and lets the surplus be **sold**. Storing pays off when buying back later costs
  more than exporting earns now (energy tax + grid fee + VAT apply to import only). Without
  any export subsidy, the break-even in SE4 was about 1.8 SEK/kWh.
- **Morning reserve (optional):** on a sunny-forecast morning (05–12, ≥ 8 kWh ahead), asks for
  **Economy** hot water so the tank still has room when the surplus arrives instead of being
  filled with grid power.
- **Legionella-safe:** comfort mode doesn't gate the pump's periodic increase, and the
  reserve stands down during a detected legionella run (BT7 ≥ 54 °C, just below the pump's periodic HW stop temp of 55 °C — match it to your `number.stop_temperature_periodic_hw_47046`) or when the tank is
  cold (BT7 ≤ 40 °C).

The payoff is mostly spring/autumn (surplus *and* heat demand); in summer only hot water
can absorb it.

## Lessons learned

**Don't push hot-water modes on a hot tank.** With solar and price both requesting
Luxury, the F730 did eight 3–5 minute compressor runs in a day, each about 20 minutes
apart, and raised a *short operating times* alarm. The pump kept trying to reach the
Luxury top-end, tripped its envelope, waited out its minimum off-time and tried again.
Fixes in this repo:
- `nibe_hw_write_enable` (default **off**): the smarts don't touch hot water at all
  unless you opt in. With it off, the pump did 13–18 hot-water charges a day of 9–64
  minutes each, none shorter than 7 minutes.
- Solar stops asking for Luxury once BT7 ≥ 50 °C.
- At least 60 minutes between HW-mode changes (was 20).

**Check that your hot-water stop temperatures are reachable.** On the F730 every hot-water
charge ended with info alarm **163 (condenser in high)**: the condenser return reached
~55 °C while BT6 (the charge sensor) was only ~47.5 °C, so the Normal stop temperature of
51 °C was never reached. The pump then cycled between BT6 46.9 °C (Normal start 47) and
~47.5 °C, with a ~10-minute compressor run every 30–60 minutes all day. That is the real
root cause of the short runs above. Enable `number.start_temperature_hw_*_4704x` /
`number.stop_temperature_hw_*_4704x` and compare the stop temps with what BT6 actually
reaches when alarm 163 (`sensor.alarm_45001`) fires. The fix here was Normal start/stop
**47/51 → 44/48 °C**: a reachable stop, a wider band, fewer and longer charges, and the
same effective top temperature.

**Legionella: the compressor alone can't keep the tank at 60 °C.** The F730 reaches ~48 °C
on the compressor, so everyday hot water is below the 50–60 °C the health authorities recommend,
whatever comfort mode the smarts pick. The weekly periodic increase is what kills legionella.
Check that it actually reaches 60 °C (BT7 history; the default here was 14 days / 55 °C and
peaked at ~57 °C). The author now runs it every 7 days to 60 °C (`number.periodic_hw_interval_47051`,
`number.stop_temperature_periodic_hw_47046`, `switch.periodic_hw_47050`).

**Watch first, then write.** Leave `nibe_write_enable` off for a day and compare the
published offsets with what you'd expect. The Grafana dashboard's "how the heat-curve
offset is built" panel is made for that.

**pyscript gotchas:** no generator expressions (use list comprehensions); wrap every
`state.get()` in `try/except` (a missing or brand-new entity raises a `NameError`); Nordpool
`raw_*` timestamps arrive as `datetime` objects, not strings.

## Grafana

`grafana/nibe-dashboard.json` expects HA's
[Prometheus integration](https://www.home-assistant.io/integrations/prometheus/) scraped by
Prometheus. On import, pick your Prometheus datasource for `DS_PROMETHEUS`.
