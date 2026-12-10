"""Local prescriptions and approximate step reconstruction from moving FIT samples."""
from contextlib import closing
from dataclasses import asdict
import json
import sqlite3

from mechanics import MILE
from performance import moving_samples


def save_plan(directory, day, session, steps, source):
    with closing(sqlite3.connect(directory / 'prescriptions.sqlite')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS plans(day TEXT PRIMARY KEY, session TEXT, steps TEXT, source TEXT)')
        db.execute('''INSERT INTO plans VALUES (?,?,?,?) ON CONFLICT(day) DO UPDATE SET
                      session=excluded.session, steps=excluded.steps, source=excluded.source
                      WHERE excluded.source != 'Calendar' OR plans.source='Calendar' ''',
                   (day.isoformat(), session, json.dumps([asdict(s) for s in steps]), source))


def prescription(directory, day):
    path = directory / 'prescriptions.sqlite'
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            row = db.execute('SELECT session, steps, source FROM plans WHERE day=?', (day.isoformat(),)).fetchone()
            if row:
                return row[0], json.loads(row[1]), row[2]


def analyze(records, steps):
    if records.empty:
        return []
    samples = moving_samples(records)
    if samples.empty:
        return []
    samples['meters'] = samples.seconds * MILE / (samples.pace_min_mi * 60)
    # Prefer the watch odometer for distance boundaries when it is continuous.
    if 'distance_mi' in samples:
        distance = samples.distance_mi * MILE
        if distance.notna().all() and distance.is_monotonic_increasing and distance.iloc[-1] > 0:
            delta = distance.diff()
            if delta.max() <= 100 and distance.iloc[0] <= 100:
                samples['meters'] = delta.fillna(distance.iloc[0])
    samples['distance'] = samples.meters.cumsum()
    rows = []
    cursor = 0
    for step in steps:
        field = 'moving' if step['duration'] == 'time' else 'distance'
        start = samples[field].iloc[cursor-1] if cursor else 0
        stop = samples[field].searchsorted(start + step['value'] - 1e-6) + 1
        part = samples.iloc[cursor:stop]
        if part.empty:
            break
        cursor = stop
        seconds = part.seconds.sum()
        actual = part[field].iloc[-1] - start
        valid = part.hr_bpm.gt(0)
        hr_seconds = part.seconds[valid].sum()
        hr = (part.hr_bpm[valid]*part.seconds[valid]).sum()/hr_seconds if hr_seconds >= .8*seconds else None
        kind, low, high = step['target']
        inside = coverage = 0
        if kind == 'speed':
            coverage = seconds
            inside = part.seconds[(MILE/(60*part.pace_min_mi)).between(low-1e-6, high+1e-6)].sum()
        elif kind == 'heart_rate' and hr is not None:
            coverage = hr_seconds
            inside = part.seconds[part.hr_bpm.between(low, high)].sum()
        rows.append(dict(step=step, pace=seconds*MILE/(part.meters.sum() or (part.seconds*MILE/(60*part.pace_min_mi)).sum()), hr=hr,
                         inside=inside, coverage=coverage, complete=actual >= .98*step['value'],
                         miles=part.meters.sum()/MILE, seconds=seconds,
                         drop=part.hr_bpm.iloc[0]-part.hr_bpm.iloc[-1] if hr is not None else None))
    return rows


def review(rows, steps):
    work = [r for r in rows if r['step']['intensity']=='active']
    expected = sum(s['intensity']=='active' for s in steps)
    complete = [r for r in work if r['complete']]
    covered = sum(r['coverage'] for r in work)
    accuracy = sum(r['inside'] for r in work)/covered if covered else None
    fade = complete[-1]['pace'] - complete[0]['pace'] if len(complete)>1 else None
    if len(complete) < expected:
        advice = 'The recording covers only part of the planned work. Check the match and any pauses before adjusting targets.'
    elif fade is not None and fade > 10:
        advice = 'The final repeat slowed by over 10 seconds per mile. Start the next comparable session more conservatively.'
    elif accuracy is not None and accuracy < .6:
        advice = 'Less than 60% of measured work time was in range. Review terrain and effort before changing the target.'
    elif accuracy is None:
        advice = 'Work steps covered. Use perceived effort to judge the session because there is no measurable target.'
    else:
        advice = 'Work steps covered. Keep this target for the next comparable session and check how the effort feels.'
    return len(complete), expected, accuracy, fade, advice


def effort_warning(runs, annotations, directory, today):
    """Recent high effort on a planned easy day can suppress this week's quality slot."""
    for r in runs.sort_values('date', ascending=False).itertuples():
        day = r.date.date()
        if not 0 <= (today-day).days <= 2:
            continue
        note = annotations.get(r.id, {})
        if (note.get('effort') or 0) < 7 or note.get('is_race') or (runs.date.dt.date == day).sum() != 1:
            continue
        saved = prescription(directory, day)
        if saved and saved[0] in ('Easy', 'Recovery', 'Long easy', 'Medium-long'):
            return f'{day:%b %d} was planned as {saved[0].lower()} but felt like {note["effort"]}/10. This week stays easy.'
    return None


def clear_plan(directory, day, include_garmin=False):
    path = directory / 'prescriptions.sqlite'
    if path.exists():
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM plans WHERE day=? AND (source='Calendar' OR (source='Garmin' AND ?))",
                       (day.isoformat(), include_garmin))
