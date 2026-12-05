#!/usr/bin/env python3
"""Rank the Roblox games most likely to break out next.

Reads one snapshot of game records from /input/<id>.in (or from the path
given as the first argument) and writes {"ranked": [...]} with at most
10 game ids to /output/<id>.out (or the second argument).

The question is which undervisited games (under 25,000 total visits)
will reach 100,000 visits within the 30 days after the snapshot. The
forecast works from the 14 daily visit counts each game carries:

- A robust current level: the median of the positive counts in the
  last 7 days. Medians ignore the single-day spikes that the kit warns
  fade within days.
- A growth rate that has to survive two checks: the Theil-Sen slope of
  log daily visits over the whole 14 days, and the same slope over the
  most recent 5 nonzero days. The rate used is the smaller of the two,
  so a spike followed by a decaying tail earns no forward growth.
  Rates are clamped to [-0.05, +0.18] per day.
- A spike veto: when the biggest single day is more than 4x the
  current level, the rate is capped at +0.03/day.
- A 30-day projection: the level compounded at the vetted rate, with
  growth fading 2% a day, scaled by a staying-power factor built from
  the favorites share and the average session length, and by the
  platform drift (the median log-slope of the established games with
  25,000+ visits: viral weeks drift up, quiet weeks down, dead weeks
  down hardest). Games with fewer than 5 nonzero days are discounted
  x0.3 — too little history to trust.
- A breakout probability from a logistic on (projected / needed - 1),
  where needed = 100,000 - visits. Picks are the games above a gate
  (0.35 normally, 0.55 when the platform drift is at most -0.015),
  strongest first, at most 10. In a hot week (drift above 0.015) young
  launches may fill leftover slots; in a dead week the gate leaves the
  list empty, which is the right answer when nothing is going to break
  out.

Standard library only. Deterministic: no randomness anywhere, ties
broken by game id.
"""

import json
import math
import os
import statistics
import sys

TARGET = 100_000
ELIGIBLE_BELOW = 25_000
PICKS_MAX = 10
HORIZON = 30

RATE_LO = -0.05
RATE_HI = 0.18
FADE = 0.98
DRIFT_GAIN = 10.0
GATE_NORMAL = 0.35
GATE_DEAD = 0.55
DRIFT_DEAD = -0.015
DRIFT_HOT = 0.015
LOGIT_WIDTH = 0.3
FAV_REF = 0.06
FAV_POWER = 0.3
SESS_REF = 15.0
SESS_POWER = 0.2
QUALITY_LO = 0.6
QUALITY_HI = 1.6
NEW_DISCOUNT = 0.3
NEW_MIN_DAYS = 5
SPIKE_RATIO = 4.0
SPIKE_RATE = 0.03


def robust_slope(points):
    """Theil-Sen slope: median of all pairwise slopes of (day, log visits).

    A single freak day moves only a minority of the pairs, so the median
    slope stays honest.
    """
    n = len(points)
    if n < 2:
        return 0.0
    diffs = []
    for a in range(n):
        xa, ya = points[a]
        for b in range(a + 1, n):
            xb, yb = points[b]
            if xb != xa:
                diffs.append((yb - ya) / (xb - xa))
    return statistics.median(diffs) if diffs else 0.0


def log_points(daily):
    """(day index, log visits) for every day with at least one visit."""
    return [(i, math.log(v)) for i, v in enumerate(daily) if v > 0]


def staying_power(game):
    """How sticky a game looks: favorites share and session length.

    Each signal is normalised against a typical value, clamped so one
    extreme cannot dominate, and combined with a mild exponent.
    """
    fav_share = game["favorites"] / max(game["visits"], 1)
    fav = min(max(fav_share / FAV_REF, 0.5), 2.0) ** FAV_POWER
    sess = min(max(game["avg_session_min"] / SESS_REF, 0.5), 2.0) ** SESS_POWER
    return min(max(fav * sess, QUALITY_LO), QUALITY_HI)


def project(level, rate, days):
    """Sum of a fading geometric ramp: level * (1 + r^k) over k days.

    The daily multiplier is (1 + rate) * FADE; the closed form avoids
    a loop and is exact for the multiplier == 1 edge case too.
    """
    mult = (1.0 + rate) * FADE
    if abs(mult - 1.0) < 1e-12:
        return level * days
    return level * (1.0 - mult ** days) / (1.0 - mult)


def breakout_chance(game, drift):
    """Probability this eligible game reaches 100k visits in 30 days."""
    daily = game["daily_visits"]
    active = [v for v in daily if v > 0]
    if not active:
        return 0.0

    recent = [v for v in daily[-7:] if v > 0]
    level = (statistics.median(recent) if len(recent) >= 3
             else statistics.median(active))

    pts = log_points(daily)
    rate = robust_slope(pts) if len(pts) >= 3 else 0.0
    tail = pts[-5:]
    rate_tail = robust_slope(tail) if len(tail) >= 3 else rate

    # Growth counts only if it is still happening right now.
    rate = min(rate, rate_tail)
    rate = max(RATE_LO, min(RATE_HI, rate))

    # One huge day is a spike, not a trend.
    if level > 0 and max(daily) / level > SPIKE_RATIO:
        rate = min(rate, SPIKE_RATE)

    visits_30d = project(level, rate, HORIZON)
    visits_30d *= staying_power(game)
    visits_30d *= math.exp(drift * DRIFT_GAIN)
    if len(active) < NEW_MIN_DAYS:
        visits_30d *= NEW_DISCOUNT

    needed = TARGET - game["visits"]
    ratio = visits_30d / needed
    return 1.0 / (1.0 + math.exp(-(ratio - 1.0) / LOGIT_WIDTH))


def platform_drift(games):
    """Median growth rate of the established games (25k+ visits).

    This reads the week itself: viral weeks drift up, normal weeks sit
    flat, quiet weeks drift down, dead weeks down hardest.
    """
    rates = []
    for game in games:
        if game["visits"] < ELIGIBLE_BELOW:
            continue
        pts = log_points(game["daily_visits"])
        if len(pts) >= 5:
            rates.append(robust_slope(pts))
    return statistics.median(rates) if rates else 0.0


def choose(snapshot):
    games = snapshot["games"]
    drift = platform_drift(games)
    gate = GATE_DEAD if drift <= DRIFT_DEAD else GATE_NORMAL

    ranked = []
    for game in games:
        if game["visits"] >= ELIGIBLE_BELOW:
            continue
        chance = breakout_chance(game, drift)
        days_active = sum(1 for v in game["daily_visits"] if v > 0)
        ranked.append((chance, game["id"], days_active))
    ranked.sort(key=lambda row: (-row[0], row[1]))

    picks = [gid for chance, gid, days in ranked
             if chance >= gate and days >= NEW_MIN_DAYS]
    picks = picks[:PICKS_MAX]

    if drift > DRIFT_HOT and len(picks) < PICKS_MAX:
        young = [gid for chance, gid, days in ranked
                 if chance >= gate and days < NEW_MIN_DAYS
                 and gid not in picks]
        picks = (picks + young)[:PICKS_MAX]
    return picks


def resolve_paths():
    """argv[1]/argv[2] win; otherwise scan /input for the snapshot."""
    if len(sys.argv) >= 3:
        return sys.argv[1], sys.argv[2]
    if len(sys.argv) == 2:
        stem = os.path.splitext(os.path.basename(sys.argv[1]))[0]
        return sys.argv[1], os.path.join("/output", stem + ".out")
    folder = "/input"
    names = sorted(n for n in os.listdir(folder) if n.endswith(".in"))
    if not names:
        raise SystemExit("no .in snapshot found in /input")
    stem = os.path.splitext(names[0])[0]
    return os.path.join(folder, names[0]), os.path.join("/output", stem + ".out")


def main():
    src, dst = resolve_paths()
    with open(src, "r", encoding="utf-8") as handle:
        snapshot = json.load(handle)
    picks = choose(snapshot)
    parent = os.path.dirname(dst)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dst, "w", encoding="utf-8") as handle:
        json.dump({"ranked": picks}, handle)


if __name__ == "__main__":
    main()
