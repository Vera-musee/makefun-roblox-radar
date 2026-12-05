#!/usr/bin/env python3
"""Rank the Roblox games most likely to break out next.

Usage: python3 main.py <snapshot.in> <answer.out>
With no arguments it reads the first *.in file in /input and writes
/output/<id>.out, matching the grader's layout.

A breakout is an undervisited game (under 25,000 total visits) that
reaches 100,000 visits within 30 days of the snapshot. The forecast
for each game is built from its 14 daily visit counts:

- Baseline: the median of the positive counts in the last 7 days.
  A median is blind to the one-day spikes the kit warns fade fast.
- Momentum: the Theil-Sen slope of log daily visits, computed over
  the full 14 days and again over the last 5 nonzero days; the
  smaller of the two is used, so growth counts only while it is
  still happening. Clamped to [-0.05, +0.18] per day.
- Spike check: if the biggest single day is more than 4x the
  baseline, the rate is capped at +0.03/day — a spike is not a trend.
- Projection: the baseline compounded at the vetted rate for 30 days
  with growth fading 2% a day (closed-form geometric sum), times a
  stickiness factor from favorites share and average session length,
  times a platform factor from the median growth of the established
  games (25,000+ visits) — viral weeks lift everyone, dead weeks
  drag everyone down. Games with fewer than 5 active days are
  discounted x0.3: too little history to trust.
- Probability: a logistic on (projected 30-day visits / visits still
  needed - 1). Picks are the games above a gate (0.35 normally,
  0.55 when the platform is shrinking), strongest first, at most 10.
  In a hot week young launches may fill leftover slots; in a dead
  week the gate leaves the list empty, which is the right answer
  when nothing is going to break out.

Standard library only. Deterministic: no randomness, ties broken by
game id.
"""

import json
import math
import os
import statistics
import sys

BREAKOUT_VISITS = 100_000
VISITS_CAP = 25_000
MAX_PICKS = 10
DAYS_AHEAD = 30

MIN_RATE = -0.05
MAX_RATE = 0.18
DAILY_FADE = 0.98
DRIFT_WEIGHT = 10.0
GATE_OPEN = 0.35
GATE_COLD = 0.55
COLD_DRIFT = -0.015
HOT_DRIFT = 0.015
LOGIT_SCALE = 0.3
FAV_TYPICAL = 0.06
FAV_EXPONENT = 0.3
SESSION_TYPICAL = 15.0
SESSION_EXPONENT = 0.2
STICK_MIN = 0.6
STICK_MAX = 1.6
YOUNG_DISCOUNT = 0.3
YOUNG_MIN_DAYS = 5
SPIKE_MULTIPLE = 4.0
SPIKE_MAX_RATE = 0.03


def theil_sen(points):
    """Median pairwise slope of (day, log visits) — robust to spikes."""
    if len(points) < 2:
        return 0.0
    slopes = []
    for i in range(len(points)):
        xi, yi = points[i]
        for j in range(i + 1, len(points)):
            xj, yj = points[j]
            if xj != xi:
                slopes.append((yj - yi) / (xj - xi))
    return statistics.median(slopes) if slopes else 0.0


def nonzero_log_series(daily):
    """(day, log visits) for each day with at least one visit."""
    return [(i, math.log(v)) for i, v in enumerate(daily) if v > 0]


def stickiness(game):
    """Favorites share and session length, each normalised and clamped."""
    share = game["favorites"] / max(game["visits"], 1)
    fav = min(max(share / FAV_TYPICAL, 0.5), 2.0) ** FAV_EXPONENT
    sess = min(max(game["avg_session_min"] / SESSION_TYPICAL, 0.5),
               2.0) ** SESSION_EXPONENT
    return min(max(fav * sess, STICK_MIN), STICK_MAX)


def geometric_sum(level, rate, days):
    """level * sum of ((1 + rate) * FADE)^k for k in 0..days-1."""
    factor = (1.0 + rate) * DAILY_FADE
    if abs(factor - 1.0) < 1e-12:
        return level * days
    return level * (1.0 - factor ** days) / (1.0 - factor)


def platform_trend(games):
    """Median Theil-Sen rate of the established games (25k+ visits)."""
    rates = []
    for game in games:
        if game["visits"] < VISITS_CAP:
            continue
        pts = nonzero_log_series(game["daily_visits"])
        if len(pts) >= 5:
            rates.append(theil_sen(pts))
    return statistics.median(rates) if rates else 0.0


def breakout_probability(game, trend):
    """Chance this eligible game reaches 100k visits in 30 days."""
    daily = game["daily_visits"]
    active_days = [v for v in daily if v > 0]
    if not active_days:
        return 0.0

    last_week = [v for v in daily[-7:] if v > 0]
    baseline = (statistics.median(last_week) if len(last_week) >= 3
                else statistics.median(active_days))

    pts = nonzero_log_series(daily)
    rate = theil_sen(pts) if len(pts) >= 3 else 0.0
    recent_rate = theil_sen(pts[-5:]) if len(pts[-5:]) >= 3 else rate
    rate = max(MIN_RATE, min(MAX_RATE, min(rate, recent_rate)))

    if baseline > 0 and max(daily) / baseline > SPIKE_MULTIPLE:
        rate = min(rate, SPIKE_MAX_RATE)

    future = geometric_sum(baseline, rate, DAYS_AHEAD)
    future *= stickiness(game)
    future *= math.exp(trend * DRIFT_WEIGHT)
    if len(active_days) < YOUNG_MIN_DAYS:
        future *= YOUNG_DISCOUNT

    still_needed = BREAKOUT_VISITS - game["visits"]
    logit = (future / still_needed - 1.0) / LOGIT_SCALE
    # A huge projection would overflow exp(); clamp the logit — the
    # probability is already ~1 or ~0 far outside [-30, 30].
    logit = max(-30.0, min(30.0, logit))
    return 1.0 / (1.0 + math.exp(-logit))


def rank_games(snapshot):
    """Up to 10 eligible game ids, strongest breakout chance first."""
    games = snapshot["games"]
    trend = platform_trend(games)
    gate = GATE_COLD if trend <= COLD_DRIFT else GATE_OPEN

    scored = []
    for game in games:
        if game["visits"] >= VISITS_CAP:
            continue
        chance = breakout_probability(game, trend)
        active = sum(1 for v in game["daily_visits"] if v > 0)
        scored.append((chance, game["id"], active))
    scored.sort(key=lambda row: (-row[0], row[1]))

    picks = [gid for chance, gid, active in scored
             if chance >= gate and active >= YOUNG_MIN_DAYS]
    picks = picks[:MAX_PICKS]

    if trend > HOT_DRIFT and len(picks) < MAX_PICKS:
        young = [gid for chance, gid, active in scored
                 if chance >= gate and active < YOUNG_MIN_DAYS
                 and gid not in picks]
        picks = (picks + young)[:MAX_PICKS]
    return picks


def input_output_paths():
    """argv wins; otherwise scan /input for the snapshot."""
    if len(sys.argv) >= 3:
        return sys.argv[1], sys.argv[2]
    if len(sys.argv) == 2:
        stem = os.path.splitext(os.path.basename(sys.argv[1]))[0]
        return sys.argv[1], os.path.join("/output", stem + ".out")
    names = sorted(n for n in os.listdir("/input") if n.endswith(".in"))
    if not names:
        raise SystemExit("no .in snapshot found in /input")
    stem = os.path.splitext(names[0])[0]
    return os.path.join("/input", names[0]), os.path.join("/output", stem + ".out")


def main():
    src, dst = input_output_paths()
    with open(src, "r", encoding="utf-8") as handle:
        snapshot = json.load(handle)
    picks = rank_games(snapshot)
    parent = os.path.dirname(dst)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dst, "w", encoding="utf-8") as handle:
        json.dump({"ranked": picks}, handle)


if __name__ == "__main__":
    main()
