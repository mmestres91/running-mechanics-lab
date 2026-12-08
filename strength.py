"""Strava strength history and local calendar preferences for one athlete."""
from contextlib import closing
from datetime import timedelta
import re
import sqlite3

import pandas as pd
import streamlit as st

FOCUS = ['Strength', 'Upper body', 'Lower body', 'Full body', 'Core']
ZONE = 'America/New_York'


def lifting_row(activity):
    sport = activity.get('sport_type') or activity.get('type')
    if sport not in ('WeightTraining', 'Workout'):
        return None
    start = pd.to_datetime(activity['start_date'], utc=True).tz_convert(ZONE)
    name = activity.get('name') or sport
    focus = 'Review' if sport == 'Workout' else 'Strength'
    if sport == 'WeightTraining':
        for pattern, label in [(r'full[ -]?body', 'Full body'), (r'lower|legs?|quads|glutes', 'Lower body'),
                               (r'upper|chest|arms|shoulders', 'Upper body'), (r'core|abs', 'Core')]:
            if re.search(r'\b(' + pattern + r')\b', name, re.I):
                focus = label
                break
    seconds = activity.get('elapsed_time') or activity.get('moving_time')
    return (str(activity['id']), start.tz_localize(None).isoformat(), name,
            seconds / 60 if seconds else None, activity.get('average_heartrate'), focus)


def save_lifts(db, rows, synced):
    db.execute('''CREATE TABLE IF NOT EXISTS lifts
        (id TEXT PRIMARY KEY, started TEXT, name TEXT, minutes REAL, bpm REAL, focus TEXT, override TEXT)''')
    db.executemany('''INSERT INTO lifts (id, started, name, minutes, bpm, focus) VALUES (?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET started=excluded.started, name=excluded.name,
        minutes=excluded.minutes, bpm=excluded.bpm, focus=excluded.focus''', rows)
    db.execute('CREATE TABLE IF NOT EXISTS lift_sync (id INTEGER PRIMARY KEY, synced TEXT)')
    db.execute('INSERT OR REPLACE INTO lift_sync VALUES (1, ?)', (synced,))


def history(directory):
    path = directory / 'strava.sqlite'
    rows, synced = [], None
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lift_sync'").fetchone():
                stamp = db.execute('SELECT synced FROM lift_sync').fetchone()
                if stamp:
                    synced = stamp[0]
                    rows = db.execute('''SELECT id, started, name, minutes, bpm, coalesce(override, focus)
                                         FROM lifts ORDER BY started DESC''').fetchall()
    frame = pd.DataFrame(rows, columns=['id', 'Date', 'Activity', 'Minutes', 'Avg HR', 'Focus'])
    frame['Date'] = pd.to_datetime(frame.Date)
    frame['Minutes'] = pd.to_numeric(frame.Minutes)
    return frame, synced


def schedule(directory, day=None, focus=None):
    path = directory / 'strength_plan.sqlite'
    if not path.exists() and day is None:
        return {}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS plan (day TEXT PRIMARY KEY, focus TEXT)')
        if day is not None:
            if focus in FOCUS:
                db.execute('INSERT OR REPLACE INTO plan VALUES (?,?)', (day.isoformat(), focus))
            else:
                db.execute('DELETE FROM plan WHERE day=?', (day.isoformat(),))
        return dict(db.execute('SELECT day, focus FROM plan'))


def minutes_text(rows):
    if rows.empty:
        return '0 min'
    total = rows.Minutes.sum(min_count=1)
    if pd.isna(total):
        return 'Time unavailable'
    return f'{total:.0f} min' + (' recorded' if rows.Minutes.isna().any() else '')


def day_label(lifts, day, plans):
    daily = lifts[lifts.Date.dt.date == day]
    planned = plans.get(day.isoformat())
    parts = [f'Plan · {planned}'] if planned else []
    for row in daily.itertuples():
        duration = f' · {row.Minutes:.0f} min' if pd.notna(row.Minutes) else ''
        parts.append(f'Logged · {row.Focus}{duration}')
    return ' / '.join(parts) or '—'


def strength_log(directory, frame, synced):
    st.subheader('Strength history')
    if not synced:
        st.info('Open Connect Strava in the sidebar and sync activities to import lifting history.')
        return
    st.caption(f'Last Strava sync · {synced} Eastern. Workout entries count only after review. You can correct labels inferred from names.')
    if frame.empty:
        st.write('No weight training or workouts found in the synced period.')
        return
    pending = frame[frame.Focus == 'Review']
    if len(pending):
        st.info(f'{len(pending)} workouts awaiting classification.')
    ordered = frame.sort_values('Focus', key=lambda s: s.ne('Review'), kind='stable').set_index('id')
    chosen = st.selectbox('Review or edit a session', list(ordered.index),
                          format_func=lambda k: f"{ordered.at[k,'Date']:%b %d, %Y %H:%M} · {ordered.at[k,'Activity']}")
    options = ['Review', *FOCUS, 'Other']
    with st.form('classify_' + chosen):
        label = st.selectbox('Session type', options, index=options.index(ordered.at[chosen, 'Focus']))
        if st.form_submit_button('Save session type'):
            with closing(sqlite3.connect(directory / 'strava.sqlite')) as db, db:
                db.execute('UPDATE lifts SET override=? WHERE id=?', (label, chosen))
            st.rerun()
    st.dataframe(frame.drop(columns='id').round(1), hide_index=True,
                 alt='Strava lifting and workout history with duration, heart rate and classification.')


def strength_summary(lifts, synced, today):
    st.subheader('Strength · last 7 days')
    if not synced:
        st.caption('No strength sync yet. Connect Strava in the sidebar to include lifting.')
        return
    recent = lifts[lifts.Date.dt.date.between(today - timedelta(days=6), today)]
    a, b, c = st.columns(3)
    a.metric('Sessions', len(recent))
    b.metric('Lifting time', minutes_text(recent))
    lower = lifts[lifts.Focus.isin(['Lower body', 'Full body'])]
    c.metric('Last lower or full body', lower.Date.max().strftime('%b %d') if len(lower) else '—')
    st.caption(f'Synced {synced} Eastern · Review workout labels in Activities → Strength. Lifting time stays separate from running mileage.')
