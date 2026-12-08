"""Conditional race-day scenarios and weekly snapshots, stored only in the local data directory."""
from contextlib import closing
from datetime import timedelta
from math import ceil
import json
import sqlite3

import pandas as pd

from mechanics import MILE
from race_goal import elapsed


def marathon_seconds(race, miles):
    # Vickers & Vertosick model 1. Velocity in m/s, training mileage in mi/week.
    v = 42195 / (race.elapsed_seconds * (42195 / (race.distance_mi * MILE)) ** 1.07)
    return 42195 / (0.16018617 + 0.83076202 * v + 0.06423826 * miles / 10)


def forecast(goal, result, race, baseline, planned, prior, paused=False):
    target = goal['seconds']
    step = 300 if goal['event'] == 'Marathon' else 60
    current = float(baseline.mean()) if not baseline.empty else None
    future = [] if paused or current is None else planned
    combined = (sum(baseline) + sum(future)) / (len(baseline) + len(future)) if current is not None else None
    model = (goal['event'] == 'Marathon' and 4.8 <= race.distance_mi * MILE / 1000 <= 22
             and current is not None)
    raw = marathon_seconds(race, combined) if model else result['estimate']
    at_current = marathon_seconds(race, current) if model else result['estimate']
    # Do not let a prior result suggest a faster conservative target.
    choices = {'slower race scenario': result['slow'], 'current mileage estimate': at_current}
    if prior is not None:
        choices['last same-distance race'] = prior.elapsed_seconds
    anchor = max(choices, key=choices.get)
    b = max(ceil(raw / step), target // step + 1) * step
    c = max(ceil(choices[anchor] / step) * step, b + step)
    return dict(a=target, b=b, c=c, raw=round(raw), current_prediction=round(at_current),
                current=round(current, 1) if current is not None else None,
                combined=round(combined, 1) if combined is not None else None,
                planned=len(future), model=model, anchor=anchor, ref=race.date.date().isoformat(),
                reference_time=round(race.elapsed_seconds), reference_miles=round(race.distance_mi, 2),
                prior=round(prior.elapsed_seconds) if prior is not None else None,
                label=result['label'], paused=paused)


def previous_race(runs, ids, today, distance):
    rows = runs[runs.id.isin(ids) & runs.elapsed_seconds.gt(0)
                & runs.date.dt.date.between(today - timedelta(days=730), today)
                & runs.distance_mi.between(distance * .97, distance * 1.03)]
    return None if rows.empty else rows.sort_values('date').iloc[-1]


def snapshot(directory, goal, today, values):
    week = (today - timedelta(days=today.weekday())).isoformat()
    event = goal['event'] + '/' + goal['day']
    payload = json.dumps(values, sort_keys=True)
    with closing(sqlite3.connect(directory / 'race_forecasts.sqlite')) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS history
            (event TEXT, week TEXT, payload TEXT, PRIMARY KEY(event,week))''')
        db.execute('''INSERT INTO history VALUES (?,?,?) ON CONFLICT(event,week)
                      DO UPDATE SET payload=excluded.payload WHERE payload != excluded.payload''',
                   (event, week, payload))
        row = db.execute('SELECT week,payload FROM history WHERE event=? AND week<? ORDER BY week DESC LIMIT 1',
                         (event, week)).fetchone()
    return (row[0], json.loads(row[1])) if row else None


def weekly_changes(old, new):
    lines = []
    for key, reason in [('a', 'saved goal'), ('b', 'race and training projection'), ('c', new['anchor'])]:
        delta = new[key] - old[key]
        change = f"{elapsed(abs(delta))} {'slower' if delta > 0 else 'faster'}" if delta else 'unchanged'
        lines.append(f'{key.upper()} · {change} ({reason})')
    for field, label in [('ref', 'Reference race'), ('reference_time', 'Race seconds'),
                         ('reference_miles', 'Race distance (mi)'), ('current', 'Completed mi/week'),
                         ('combined', 'Blended mi/week'), ('planned', 'Remaining build weeks'),
                         ('prior', 'Previous finish (seconds)'), ('paused', 'Plan paused'),
                         ('label', 'A assessment'), ('anchor', 'C reference')]:
        if old[field] != new[field]:
            lines.append(f"{label} · {old[field]} → {new[field]}")
    if old['raw'] != new['raw']:
        lines.append(f"Before rounding, B moved from {elapsed(old['raw'])} to {elapsed(new['raw'])}.")
    return lines
