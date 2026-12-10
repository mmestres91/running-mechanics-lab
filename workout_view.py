"""Garmin workout preview, export and optional publishing."""
from datetime import timedelta

import streamlit as st

from garmin_workouts import RUNS, INTERVALS, build_steps, encode_fit, target_range, workout_name
from mechanics import MILE
from adaptive import scheduled_target
from execution import save_plan, clear_plan
from performance import DISTANCES


def planned_runs(dates, schedules, today, event):
    result = {}
    for monday, schedule in zip(dates, schedules):
        for offset, row in enumerate(schedule.itertuples()):
            day = monday + timedelta(days=offset)
            if day >= today and row.Session in RUNS and row.Miles > 0:
                result[day] = (row.Session, row.Miles, DISTANCES[event] if row.Session == 'Race' else None)
    return result


def format_target(target):
    kind, low, high = target
    if kind == 'speed':
        def pace(speed):
            minutes, seconds = divmod(round(MILE/speed), 60)
            return f'{minutes}:{seconds:02d}'
        return f'{pace(high)}–{pace(low)}/mi'
    if kind == 'heart_rate':
        return f'{low}–{high} bpm'
    return 'Open'


def workout_panel(directory, today, selected, dates, schedules, event, paused, anchor=None, switch=None, effort_dates=(), rest_dates=()):
    from garmin_publish import delivery_panel
    runs = planned_runs(dates, schedules, today, event)
    with st.container(border=True):
        st.subheader('Garmin workouts', anchor=False)
        if paused:
            st.info('Workout export and publishing are paused while pain or illness is selected.')
            return
        for day in rest_dates:
            if day < today + timedelta(days=7):
                clear_plan(directory, day)
        for date, (kind, distance, race_km) in runs.items():
            if date < today + timedelta(days=7):
                save_plan(directory, date, kind, build_steps(kind, distance, scheduled_target(kind, None if date in effort_dates else anchor, date, switch), race_km), 'Calendar')
        available = [d for d in runs if selected <= d < selected + timedelta(days=7)]
        if not available:
            st.caption('No upcoming runs to export in this week. Select a later training week above.')
        else:
            day = st.selectbox('Planned run', available,
                               format_func=lambda d: f'{d:%a, %b %d} · {runs[d][0]} · {runs[d][1]:g} mi')
            session, miles, km = runs[day]
            key = f'workout_{day}_{session}'
            recommendation = scheduled_target(session, None if day in effort_dates else anchor, day, switch)
            if day in effort_dates:
                st.caption('Weather override · Open target for batch sync. Custom targets below apply to this send.')
            choices = ['Open', 'Pace', 'Heart rate']
            if recommendation[0] == 'speed':
                choices.insert(0, 'Coach')
                st.caption('Current fitness · ' + format_target(recommendation))
            kind = st.segmented_control('Target for work steps', choices,
                                        default=choices[0], key=key+'_kind') or 'Open'
            low = high = None
            if kind in ('Pace', 'Heart rate'):
                grid = st.grid(2, min_column_width=145)
                if kind == 'Pace':
                    low = grid.cell().text_input('Fast pace (min/mi)', placeholder='m:ss', key=key+'_fast')
                    high = grid.cell().text_input('Slow pace (min/mi)', placeholder='m:ss', key=key+'_slow')
                else:
                    low = grid.cell().number_input('Lower bpm', 1, 255, value=None, key=key+'_low')
                    high = grid.cell().number_input('Upper bpm', 1, 255, value=None, key=key+'_high')
            warmup = cooldown = 1.
            if session in INTERVALS:
                st.caption('The two efforts and recovery are timed. Actual mileage depends on pace. Warm-up and cool-down have open targets.')
                grid = st.grid(2, min_column_width=145)
                warmup = grid.cell().number_input('Warm-up (mi)', .1, 25., 1., .1, key=key+'_warm')
                cooldown = grid.cell().number_input('Cool-down (mi)', .1, 25., 1., .1, key=key+'_cool')
            try:
                target = recommendation if kind == 'Coach' else target_range(kind, low, high)
                steps = build_steps(session, miles, target, km, warmup, cooldown)
            except ValueError as exc:
                st.info(str(exc))
                return
            for i, step in enumerate(steps, 1):
                duration = f'{step.value / 60:g} min' if step.duration == 'time' else f'{step.value/MILE:.2f} mi'
                st.write(f'**{i}. {step.name}** · {duration} · {format_target(step.target)}')
            name = workout_name(day, session, miles)
            st.download_button('Download Garmin workout (.fit)', encode_fit(name, steps),
                               file_name=f'{day.isoformat()}-{session.replace(" ", "-")}.fit',
                               mime='application/octet-stream', on_click=save_plan,
                               args=(directory, day, session, steps, 'FIT download'), icon=':material/download:')
            st.caption(f'Watch name · {name}. Downloads save a local copy of the prescription for review.')
            with st.expander('Transfer to Forerunner 955 by USB'):
                st.write('Connect your watch with a data cable. Open its internal storage using an MTP-compatible file manager on macOS. Copy the FIT file to GARMIN/NewFiles, disconnect and let the watch process it. On the watch choose Run → Training → Workouts.')
                st.markdown('[Garmin FIT transfer instructions](https://developer.garmin.com/fit/cookbook/encoding-workout-files/)')
        delivery_panel(directory, today, runs, (day, name, steps) if available else None, anchor, switch, effort_dates, rest_dates)
