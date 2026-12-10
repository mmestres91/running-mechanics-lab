"""Local race target and evidence from tagged performances."""
from datetime import date
import json
from tempfile import NamedTemporaryFile

import pandas as pd
import streamlit as st

from race_banner import race_banner
from mechanics import MILE
from performance import DISTANCES


def elapsed(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02}:{seconds:02}'


def parse_time(text):
    parts = text.strip().split(':')
    if len(parts) != 3 or not all(p.isascii() and p.isdecimal() for p in parts):
        raise ValueError
    hours, minutes, seconds = map(int, parts)
    if hours > 99 or minutes >= 60 or seconds >= 60 or not (hours or minutes or seconds):
        raise ValueError
    return hours * 3600 + minutes * 60 + seconds


def save_goal(directory, name, event, day, seconds):
    value = dict(name=name.strip() or event, event=event, day=day.isoformat(), seconds=seconds)
    with NamedTemporaryFile(dir=directory, mode='w', delete=False) as temp:
        json.dump(value, temp)
    from pathlib import Path
    Path(temp.name).replace(directory / 'race_goal.json')


def goal_editor(directory, today):
    path = directory / 'race_goal.json'
    goal = json.loads(path.read_text()) if path.exists() else {}
    with st.expander('Edit race goal' if goal else 'Set a race goal', expanded=not goal):
        with st.form('target_race'):
            name = st.text_input('Race name', goal.get('name', ''), max_chars=100)
            event = st.selectbox('Race distance', list(DISTANCES), index=list(DISTANCES).index(goal.get('event', 'Marathon')))
            day = st.date_input('Race day', date.fromisoformat(goal['day']) if goal else None)
            clock = st.text_input('Target time (h:mm:ss)', elapsed(goal['seconds']) if goal else '')
            if st.form_submit_button('Save race goal'):
                try:
                    seconds = parse_time(clock)
                except ValueError:
                    st.error('Enter a finish time in h:mm:ss format.')
                else:
                    if day is None or day < today:
                        st.error('Choose today or a future race day.')
                    else:
                        save_goal(directory, name, event, day, seconds)
                        st.rerun()
    return goal


def race_focus(goal, today, runs, race_ids, pace_label, banner):
    if not goal:
        return None
    day = date.fromisoformat(goal['day'])
    left = (day - today).days
    if left < 0:
        st.caption('This race has passed. Set your next goal above.')
        return None
    distance = DISTANCES[goal['event']]
    seconds = goal['seconds']
    miles = distance * 1000 / MILE
    graphic, description = race_banner(goal['name'], day, left, elapsed(seconds), pace_label(seconds / miles))
    banner.image(graphic, alt=description, width="stretch")
    with st.expander('Goal splits and progress'):
        splits = {name: elapsed(seconds * km / distance) for name, km in DISTANCES.items() if km <= distance}
        st.write('Even pace  ·  ' + '  ·  '.join(f'{name} {clock}' for name, clock in splits.items()))
        races = runs[runs.id.isin(race_ids) & runs.distance_mi.gt(0) & runs.elapsed_seconds.gt(0)].sort_values('date')
        if races.empty:
            st.caption('Tag a race in Run detail to compare it with the goal.')
        else:
            projections = races.elapsed_seconds * (miles / races.distance_mi) ** 1.06
            gaps = projections - seconds
            st.dataframe(pd.DataFrame({
                'Race date': races.date.dt.date, 'Miles': races.distance_mi.round(2),
                'Race time': races.elapsed_seconds.map(elapsed),
                'Goal-distance equivalent': projections.map(elapsed),
                'Gap to goal': gaps.map(lambda gap: ('+' if gap > 0 else '−' if gap < 0 else '') + elapsed(abs(gap))),
            }), hide_index=True, alt='Race times and equivalent finishes compared with the goal.')
            st.caption('Positive gaps mean slower than goal. Riegel equivalents extrapolate from tagged race times. Short races provide limited evidence of marathon endurance.')
    return left


def weekly_focus(event, days, prioritize_recovery):
    if prioritize_recovery:
        return 'Prioritize recovery. Reassess before adding a harder session or lengthening your long run.'
    if days == 0:
        return 'Race day. Follow your practiced pacing and fueling plan.'
    if days <= 7:
        return 'Race week. Keep pre-race runs short and familiar. Count the race in your planned miles.'
    if days <= (21 if event == 'Marathon' else 10):
        return 'Taper. Reduce the length of your usual runs and avoid adding a new challenge.'
    if days > 84:
        return 'Build consistency. Repeat a familiar easy route and keep your long run conversational.'
    if event in ('Marathon', 'Half marathon'):
        return 'Practice race fueling on a familiar long run. Review second-half heart rate and form before extending distance.'
    return 'Practice controlled stretches at target pace on a familiar route, with easy running between efforts.'
