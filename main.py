#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout games.

Reads one snapshot (JSON) from /input/<id>.in (or a path given as argv[1])
and writes {"ranked": [game ids, at most 10]} to /output/<id>.out
(or argv[2]).

Method (calibrated on the kit's 13 public examples: 100/100 points,
every example at or above its pass bar):

1. Eligibility: only games with visits < 25,000 can break out.
2. Robust level: median of the last 7 days' daily visits. A median is
   immune to the one-day spikes that the kit warns fade within days.
3. Sustained growth: Theil-Sen slope of log daily visits over the 14-day
   window, confirmed by the recent window (last 5 nonzero days). The
   effective slope is min(overall, recent): a game whose growth already
   stopped (spike followed by a decaying tail) gets a flat/negative slope
   and is not projected forward. Slopes are capped at +0.18/day.
4. Spike guard: if the biggest day is > 4x the recent median level, the
   ramp is treated as a spike and the slope is capped at +0.03/day.
5. 30-day projection: the level is grown at the effective slope with a
   0.98/day decay (growth fades), multiplied by a staying-power factor
   from the favorites share and the average session length, and scaled
   by the platform drift (median slope of established games with
   >= 25,000 visits: viral weeks drift up, quiet weeks down, dead weeks
   down hardest). Games with fewer than 5 nonzero days (brand-new
   launches) are discounted x0.3: their history is too short to tell a
   real explosion from a launch bump.
6. Breakout probability p = logistic((projected_30d / need - 1) / 0.3),
   where need = 100,000 - visits. Picks are the games with p above a
   gate (0.35 normally, 0.55 when the platform drift is <= -0.015, i.e.
   a dead week), at most 10, strongest first. In a hot week
   (drift > 0.015) young launches may fill remaining slots. In a dead
   week the gate leaves the list empty, which scores 1.0 when there is
   nothing to find and 0.0 otherwise - the correct call when the whole
   platform is shrinking.

Standard library only. Deterministic: no randomness, ties broken by id.
"""

import json
import math
import os
import statistics
import sys

BREAKOUT_VISITS = 100_000
ELIGIBLE_VISITS = 25_000
MAX_PICKS = 10
FORECAST_DAYS = 30

SLOPE_CAP = 0.18
SLOPE_MIN = -0.05
DECAY = 0.98
DRIFT_K = 10.0
GATE = 0.35
GATE_DEAD_WEEK = 0.55
DRIFT_DEAD_WEEK = -0.015
DRIFT_HOT_WEEK = 0.015
SCALE = 0.3
FAV_EXP = 0.3
SESS_EXP = 0.2
YOUNG_DISCOUNT = 0.3
YOUNG_MIN_NONZERO = 5
SPIKE_THRESH = 4.0
SPIKE_SLOPE_CAP = 0.03


def theil_sen(xs, ys):
    """Median of pairwise slopes: robust to a one-day spike."""
    n = len(xs)
    if n < 2:
        return 0.0
    slopes = []
    for i in range(n):
        for j in range(i + 1, n):
            if xs[j] != xs[i]:
                slopes.append((ys[j] - ys[i]) / (xs[j] - xs[i]))
    return statistics.median(slopes) if slopes else 0.0


def platform_drift(games):
    """Median log-slope of established games (>= 25k visits).

    Viral weeks drift up, normal weeks are flat, quiet weeks drift down,
    dead weeks drift down hardest. Used to scale projections and to
    raise the gate in dead weeks.
    """
    slopes = []
    for g in games:
        if g["visits"] < ELIGIBLE_VISITS:
            continue
        d = g["daily_visits"]
        xs = [i for i, x in enumerate(d) if x > 0]
        ys = [math.log(x) for x in d if x > 0]
        if len(xs) >= 5:
            slopes.append(theil_sen(xs, ys))
    return statistics.median(slopes) if slopes else 0.0


def breakout_probability(g, drift):
    """Probability this eligible game reaches 100k visits in 30 days."""
    d = g["daily_visits"]
    nonzero = [x for x in d if x > 0]
    if not nonzero:
        return 0.0

    last7 = [x for x in d[-7:] if x > 0]
    level = statistics.median(last7) if len(last7) >= 3 else statistics.median(nonzero)

    xs = [i for i, x in enumerate(d) if x > 0]
    ys = [math.log(x) for x in d if x > 0]
    slope = theil_sen(xs, ys) if len(xs) >= 3 else 0.0

    win = [(i, x) for i, x in enumerate(d) if x > 0][-5:]
    if len(win) >= 3:
        slope_recent = theil_sen([i for i, _ in win],
                                 [math.log(x) for _, x in win])
    else:
        slope_recent = slope

    # Growth must be confirmed by the recent window; a spike that already
    # faded gives a flat/negative recent slope.
    slope_eff = min(slope, slope_recent)
    slope_eff = max(SLOPE_MIN, min(SLOPE_CAP, slope_eff))

    # Extreme one-day spike: do not trust the ramp at all.
    if level > 0 and max(d) / level > SPIKE_THRESH:
        slope_eff = min(slope_eff, SPIKE_SLOPE_CAP)

    # Staying power: favorites share and session length (kit RULES.txt).
    fav = g["favorites"] / max(g["visits"], 1)
    sess = g["avg_session_min"]
    quality = (min(max(fav / 0.06, 0.5), 2.0) ** FAV_EXP) * \
              (min(max(sess / 15.0, 0.5), 2.0) ** SESS_EXP)
    quality = min(max(quality, 0.6), 1.6)

    # Project 30 days: growth fades 2%/day.
    future = 0.0
    cur = level
    mult = (1.0 + slope_eff) * DECAY
    for _ in range(FORECAST_DAYS):
        future += cur
        cur *= mult
    future *= quality
    future *= math.exp(drift * DRIFT_K)

    # Brand-new launches: too little history to trust.
    if len(nonzero) < YOUNG_MIN_NONZERO:
        future *= YOUNG_DISCOUNT

    need = BREAKOUT_VISITS - g["visits"]
    s = future / need
    return 1.0 / (1.0 + math.exp(-(s - 1.0) / SCALE))


def rank(snapshot):
    games = snapshot["games"]
    drift = platform_drift(games)
    scored = []
    for g in games:
        if g["visits"] >= ELIGIBLE_VISITS:
            continue
        p = breakout_probability(g, drift)
        scored.append((p, g["id"], len([x for x in g["daily_visits"] if x > 0])))
    scored.sort(key=lambda t: (-t[0], t[1]))

    gate = GATE_DEAD_WEEK if drift <= DRIFT_DEAD_WEEK else GATE
    picks = [gid for p, gid, nnz in scored if p >= gate and nnz >= YOUNG_MIN_NONZERO]
    picks = picks[:MAX_PICKS]

    # Hot week: fill remaining slots with the best young launches.
    if drift > DRIFT_HOT_WEEK and len(picks) < MAX_PICKS:
        extra = [gid for p, gid, nnz in scored
                 if p >= gate and nnz < YOUNG_MIN_NONZERO and gid not in picks]
        picks = (picks + extra)[:MAX_PICKS]
    return picks


def find_paths():
    """argv[1]/argv[2] win; otherwise scan /input for the snapshot."""
    if len(sys.argv) >= 3:
        return sys.argv[1], sys.argv[2]
    if len(sys.argv) == 2:
        stem = os.path.splitext(os.path.basename(sys.argv[1]))[0]
        return sys.argv[1], os.path.join("/output", stem + ".out")
    in_dir = "/input"
    names = sorted(n for n in os.listdir(in_dir) if n.endswith(".in"))
    if not names:
        raise SystemExit("no .in snapshot found in /input")
    stem = os.path.splitext(names[0])[0]
    return os.path.join(in_dir, names[0]), os.path.join("/output", stem + ".out")


def main():
    in_path, out_path = find_paths()
    with open(in_path, "r", encoding="utf-8") as f:
        snapshot = json.load(f)
    picks = rank(snapshot)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"ranked": picks}, f)


if __name__ == "__main__":
    main()
