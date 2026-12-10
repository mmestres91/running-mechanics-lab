"""Read-only marathon evidence. All windows use local running dates."""
from contextlib import closing
from datetime import timedelta
import json
import sqlite3

import pandas as pd

from coaching import matched_efforts
from mechanics import number
from race_goal import elapsed
from recovery import recovery_trends
from training_plan import race_evidence


def window(runs, end, days):
    return runs.loc[runs.date.dt.date.between(end - timedelta(days=days-1), end)]


def completed_weeks(runs, today):
    monday = today - timedelta(days=today.weekday())
    if runs.empty:
        return []
    earliest = runs.date.min().date()
    return [monday - timedelta(weeks=i) for i in range(1, 13)
            if monday - timedelta(weeks=i) > earliest]


def weekly_stats(runs, monday):
    rows = window(runs, monday + timedelta(days=6), 7)
    return dict(miles=float(rows.distance_mi.sum()), days=rows.date.dt.date.nunique(),
                longest=number(rows.distance_mi.max()), runs=len(rows))


def stored_plans(directory, start, end):
    path = directory / 'prescriptions.sqlite'
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        return [(pd.Timestamp(day).date(), session, json.loads(steps)) for day,session,steps in
                db.execute('SELECT day,session,steps FROM plans WHERE day BETWEEN ? AND ? ORDER BY day DESC',
                           (start.isoformat(), end.isoformat()))]


def forecast_change(directory, goal, monday):
    path = directory / 'race_forecasts.sqlite'
    if not path.exists() or not goal:
        return None
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute('SELECT payload FROM history WHERE event=? AND week IN (?,?) ORDER BY week',
                          (goal['event']+'/'+goal['day'], (monday-timedelta(days=7)).isoformat(),
                           monday.isoformat())).fetchall()
    if len(rows) == 2:
        old, new = [json.loads(row[0]) for row in rows]
        if old['a'] == new['a']:
            return new['raw'] - old['raw']


def evidence(runs, annotations, goal, end, directory, drift_for, pairs=None):
    ids = {k for k,v in annotations.items() if v.get('is_race')}
    race = race_evidence(runs, ids, goal, end)
    if pairs is None:
        pairs = matched_efforts(runs, annotations, end)
    recent = window(runs, end, 42)
    long = recent[~recent.id.isin(ids) & recent.distance_mi.gt(0)].nlargest(1, 'distance_mi')
    weeks = completed_weeks(runs, end)[:4]
    volume = [weekly_stats(runs, w)['miles'] for w in weeks]
    recovery = recovery_trends(directory, end)
    comparable = [r for r in recovery.values() if r['baseline'] is not None]
    longest = None if long.empty else float(long.iloc[0].distance_mi)
    drift = drift_for(long.iloc[0].id) if longest and longest >= 8 else None
    return dict(speed=round(race.equivalent)-goal['seconds'] if race is not None else None,
                race_date=race.date.date() if race is not None else None,
                limited=race is not None and ((end-race.date.date()).days > 90 or race.distance_mi < 12.8),
                volume=sum(volume)/4 if len(volume)==4 else None,
                longest=longest, drift=drift,
                aerobic=float(pairs['Change (bpm)'].median()) if len(pairs)>=3 else None,
                pairs=len(pairs), flags=sum(bool(x['flag']) for x in comparable) if comparable else None,
                signals=len(comparable))


def assessment(e, weekly, long_goal):
    """Thresholds describe the evidence, not probability of a finish time."""
    rows = []
    def add(label, value, display, status, reference):
        rows.append({'Component':label, 'Now':display if value is not None else '—',
                     'Assessment':status if value is not None else 'Need data', 'Reference':reference})
    speed = e['speed']
    add('Race speed', speed, ('+' if (speed or 0)>0 else '−' if speed else '') + elapsed(abs(speed or 0)),
        'Limited evidence' if e['limited'] else 'Gap' if (speed or 0)>0 else 'On target',
        'Time vs goal · ' + (str(e['race_date']) if e['race_date'] else 'tag a race'))
    for label,key,target,period in [('Weekly volume','volume',weekly,'4 complete weeks'),
                                    ('Long run','longest',long_goal,'42 days, excluding races')]:
        x=e[key]
        add(label,x,f'{x or 0:.1f} mi', 'Tracking' if not target else 'On track' if (x or 0)>=.9*target else 'Building',
            (f'{target:.1f} mi planned · ' if target else '') + period)
    add('Aerobic trend',e['aerobic'],f"{e['aerobic'] or 0:+.1f} bpm",
        'Higher HR' if (e['aerobic'] or 0)>3 else 'Lower HR' if (e['aerobic'] or 0)<-3 else 'Stable',
        f"{e['pairs']} matched pairs · two 28-day windows")
    add('Long-run durability',e['drift'],f"{e['drift'] or 0:+.1f}%",
        'Review drift' if (e['drift'] or 0)>5 else 'Steady', 'HR change at similar speed · longest run ≥8 mi')
    add('Recovery',e['flags'],f"{e['flags'] or 0}/{e['signals']} flagged",
        'Review' if e['flags'] else 'Usual range', '7 days vs prior 28 · Garmin')
    return rows


def priority(e, weekly, long_goal, lighter, paused, days_left):
    if paused:
        return 'Training paused', 'Leave benchmark sessions on hold while pain or illness is selected.'
    if lighter or (e['flags'] or 0)>=2:
        return 'Protect recovery', 'Keep the next run conversational and reassess before any benchmark.'
    if days_left <= 20:
        return 'Protect the taper', 'Follow the reduced plan. Leave any unresolved gaps for race strategy rather than adding workouts.'
    if e['volume'] is None or not e['volume']:
        return 'Check training coverage', 'Review the last four complete weeks for missing runs before interpreting mileage.'
    if long_goal and (e['longest'] or 0)<.9*long_goal:
        return 'Build long-run endurance', f"The longest recent training run is {long_goal-(e['longest'] or 0):.1f} mi below the planned long run. Keep it easy and avoid making up missed miles."
    if (e['drift'] or 0)>5:
        return 'Check late-run effort', 'Repeat a familiar easy route and compare both halves under similar conditions.'
    if weekly and e['volume']<.9*weekly:
        return 'Build consistency', f"The four-week average is {weekly-e['volume']:.1f} mi below this week’s plan. Keep the scheduled rhythm and skip catch-up mileage."
    if e['speed'] is None or e['limited']:
        return 'Refresh the race evidence', 'Use a recent tagged race to reassess the goal. A controlled benchmark can track progress separately.'
    if e['speed']>0:
        return 'Close the speed gap', f"The race equivalent is {elapsed(e['speed'])} behind goal. Use current training paces and compare the next controlled effort."
    return 'Maintain consistency', 'Repeat the scheduled training pattern and check whether effort stays steady as runs lengthen.'


def weekly_review(runs, annotations, lifts, synced, directory, goal, monday):
    end = monday + timedelta(days=6)
    stats = weekly_stats(runs,monday)
    previous = monday-timedelta(days=7)
    prior = weekly_stats(runs,previous) if runs.date.min().date()<previous else None
    dates = set(window(runs,end,7).date.dt.date)
    plans = stored_plans(directory,monday,end)
    pairs = matched_efforts(runs,annotations,end)
    recovery = recovery_trends(directory,end)
    measures = [x for x in recovery.values() if x['baseline'] is not None]
    return dict(**stats, prior=prior, planned=len(plans), matched=sum(d in dates for d,_,_ in plans),
                lifts=int(lifts.Date.dt.date.between(monday,end).sum()) if synced else None,
                hr=pairs['Change (bpm)'].median() if len(pairs)>=3 else None,
                flags=sum(bool(x['flag']) for x in measures) if measures else None,
                signals=len(measures), forecast=forecast_change(directory,goal,monday))
