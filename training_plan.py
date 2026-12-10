"""Race evidence and a rolling, history-based running calendar."""
from datetime import date, timedelta
from itertools import combinations
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import plotly.graph_objects as go

import pandas as pd
import streamlit as st

from adjustments import adjusted_slots, source_index
from schedule_view import calendar_editor, forecast_panel, indexed
from execution import effort_warning
from workout_view import workout_panel, format_target, planned_runs
from adaptive import LIBRARY, choose, fitness, personalized, suggested
from phase_view import paces, clock
from strength import FOCUS, schedule, day_label
from mechanics import MILE
from performance import DISTANCES
from race_goal import elapsed

DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def race_evidence(runs, race_ids, goal, today):
    distance = DISTANCES[goal['event']] * 1000 / MILE
    end = pd.Timestamp(today) + pd.Timedelta(days=1)
    races = runs.loc[runs.id.isin(race_ids) & runs.date.lt(end)
                     & runs.elapsed_seconds.gt(0) & runs.distance_mi.gt(0)].copy()
    races['equivalent'] = races.elapsed_seconds * (distance / races.distance_mi) ** 1.06
    current = races[races.date >= end - pd.Timedelta(days=180)]
    if current.empty:
        return None
    # A longer race is more informative for a marathon than a recent short race.
    longest = current.distance_mi.max()
    return current[current.distance_mi >= longest * .95].sort_values('date').iloc[-1]


def readiness(runs, race_ids, goal, today, baseline, pairs):
    title = 'Sub-3 readiness' if goal['event'] == 'Marathon' and goal['seconds'] == 10800 else 'Race readiness'
    st.subheader(title)
    sample = runs[runs.date.dt.date.between(today - timedelta(days=41), today)]
    longest = sample.distance_mi.max()
    target = DISTANCES[goal['event']] * 1000 / MILE
    race = race_evidence(runs, race_ids, goal, today)
    race_col, distance_col, efficiency_col = st.columns(3)
    if race is None:
        race_col.metric('Race equivalent', '—')
        race_col.caption('No tagged race in the last 180 days.')
    else:
        gap = round(race.equivalent) - goal['seconds']
        race_col.metric('Race equivalent', elapsed(race.equivalent))
        race_col.caption(f"{race.date:%b %d} · {race.distance_mi:.1f} mi · {elapsed(abs(gap))} " +
                         ('behind goal' if gap > 0 else 'ahead of goal' if gap < 0 else 'from goal'))
    distance_col.metric('Longest run in 42 days', f'{longest:.1f} mi' if pd.notna(longest) else '—')
    if not baseline.empty:
        distance_col.caption(f'{baseline.median():.1f} mi/week median · {len(baseline)} completed weeks')
    if len(pairs) >= 3:
        efficiency_col.metric('Matched heart rate', f"{pairs['Change (bpm)'].median():+.0f} bpm")
    else:
        efficiency_col.metric('Matched heart rate', '—')
    efficiency_col.caption(f'{len(pairs)} pairs · Two consecutive 28-day windows')
    if baseline.empty or pd.isna(longest):
        st.write('More recent consistent mileage is needed to assess endurance.')
    elif race is None:
        st.write('Race speed is unconfirmed. Tag a recent race in Run detail to compare your result with the goal.')
    elif race.equivalent > goal['seconds']:
        st.write('Your reference race projects slower than goal pace. Keep easy runs conversational and use your next race to reassess the target.')
    elif race.distance_mi < target * .49:
        st.write('Your shorter race supports the speed target. A longer race would give a clearer picture of endurance.')
    else:
        st.write('The reference race supports the time goal. Review how well you sustain effort on longer runs before settling on race pace.')
    if pd.notna(longest) and longest < target * .5:
        st.write('Your longest recent run covers less than half the race distance. Make consistent long runs the priority before extending goal-pace work.')
    previous = runs[runs.id.isin(race_ids) & runs.distance_mi.between(target * .97, target * 1.03)
                    & runs.elapsed_seconds.gt(0)].sort_values('date')
    if not previous.empty:
        last = previous.iloc[-1]
        st.caption(f"Last tagged race near goal distance · {last.date:%b %d, %Y} · {elapsed(last.elapsed_seconds)} elapsed")
    st.caption('The longest tagged race in 180 days anchors the Riegel estimate. Short races can overstate marathon performance. Heart rate and mileage provide context.')


def training_days(runs, today):
    prior = runs[runs.date.dt.date.between(today - timedelta(days=42), today - timedelta(days=1))]
    daily = prior.groupby(prior.date.dt.normalize()).distance_mi.sum()
    if daily.empty:
        return []
    counts = daily.groupby(daily.index.dayofweek).size()
    count = max(1, min(7, round(len(daily) / 6)))
    def preference(slots):
        triples = sum((i + 1) % 7 in slots and (i + 2) % 7 in slots for i in slots)
        return sum(counts[i] for i in slots) - 3 * triples
    chosen = max(combinations(sorted(counts.index), min(count, len(counts))), key=preference)
    return [DAYS[i] for i in chosen]


def default_block(runs, today, goal, baseline):
    monday = today - timedelta(days=today.weekday())
    weights = range(1, len(baseline) + 1)
    weighted = sum(m * w for m, w in zip(baseline, weights)) / sum(weights)
    initial = max(1, round((weighted + min(baseline.iloc[-1], weighted * 1.35)) / 2))
    history = runs[runs.date.dt.date.between(monday - timedelta(days=30), monday - timedelta(days=1))]
    longest = history.distance_mi.max()
    days = training_days(runs, monday)
    return dict(race=goal['day'], event=goal['event'], start=monday.isoformat(),
                initial=initial, peak=round(initial * (1.8 if goal['event'] == 'Marathon' else 1.35)),
                longest=round(longest, 1) if pd.notna(longest) else initial * .3,
                days=days, long_day=days[-1] if days else 'Sunday')


def save_block(path, block):
    with NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as temp:
        json.dump(block, temp)
    Path(temp.name).replace(path)


def allocation(total, long_miles, slots, long_index):
    """Distribute half-mile units without losing the weekly remainder."""
    if not slots:
        return {}
    result = {}
    if long_index in slots:
        result[long_index] = long_miles
    others = [i for i in slots if i != long_index]
    if others:
        units = round((total - sum(result.values())) * 2)
        base, extra = divmod(units, len(others))
        for n, index in enumerate(others):
            result[index] = (base + (n < extra)) / 2
    return result


def build_block(block, today, baseline, lighter):
    race_day = date.fromisoformat(block['race'])
    anchor = date.fromisoformat(block['start'])
    monday = today - timedelta(days=today.weekday())
    last = (race_day - anchor).days // 7
    taper = 3 if block['event'] == 'Marathon' else 2
    peak_index = last - taper
    peak = block['peak']
    previous = block['initial']
    previous_long = block['longest']
    weeks = []
    for i in range(last + 1):
        start = anchor + timedelta(weeks=i)
        remaining = last - i
        # If the fourth week is the peak, bring its recovery week forward.
        cutback = i < peak_index and ((i + 1) % 4 == 0 or (i == peak_index - 1 and peak_index % 4 == 3))
        if start == monday:
            # Reconcile the build with completed training, including missed weeks.
            recent_ceiling = max(baseline.tail(3)) * 1.1
            previous = min(previous, recent_ceiling)
        if remaining < taper:
            phase = 'Race week' if remaining == 0 else 'Taper'
            factor = [.20, .55, .80][remaining]
            total = round(previous * factor)
            long_run = 0 if not remaining else round(previous_long * factor * 2) / 2
        elif cutback:
            phase = 'Cutback'
            total = round(previous * .80)
            long_run = round(previous_long * .75 * 2) / 2
        else:
            phase = 'Peak' if i == peak_index else ('Specific' if remaining <= 11 else 'Base')
            if i:
                previous = min(peak, previous + min(2, previous * .09))
            previous = min(previous, peak)
            if start == monday:
                previous = min(previous, recent_ceiling)
            total = round(previous)
            previous_long = min(previous_long * (1.075 if i else 1), total * .4,
                                20 if block['event'] == 'Marathon' else 14)
            long_run = round(previous_long * 2) / 2
        if start == monday and lighter and remaining:
            phase = 'Recovery'
            total = round(total * .85)
            long_run = round(long_run * .8 * 2) / 2
        if start < monday:
            continue
        slots = [n for n, name in enumerate(DAYS) if name in block['days']]
        long_index = DAYS.index(block['long_day'])
        if remaining == 0:
            slots = [n for n in slots if n < race_day.weekday() - 1]
            long_index = None
        miles = allocation(total, min(long_run, total), slots, long_index)
        if remaining == 0:
            miles[race_day.weekday()] = DISTANCES[block['event']] * 1000 / MILE
        weeks.append(dict(start=start, phase=phase, miles=miles, long_index=long_index))
    return weeks


def adaptive_start(block):
    """Previously enabled blocks were active from the beginning."""
    if block.get('adaptive'):
        return date.fromisoformat(block.get('adaptive_start') or block['start'])


def adaptive_controls(block, path, today):
    start = adaptive_start(block)
    first = date.fromisoformat(block['start'])
    last = date.fromisoformat(block['race']) - timedelta(days=1)
    if today > last:
        return start
    with st.container(border=True):
        st.subheader('Adaptive workouts', anchor=False)
        if start is None:
            st.write('Standard workouts · No switch scheduled')
        elif start > today:
            st.write(f'**Scheduled for {start:%a, %b %d, %Y}** · Standard workouts until then')
        else:
            st.write(f'**Active** · Started {start:%b %d, %Y}')
        proposed = st.date_input('Start adaptive workouts on', value=max(first, today, start or today),
                                 min_value=max(today, first), max_value=last, required=True,
                                 key=f"adaptive_date_{block['race']}_{start}")
        week_number = (proposed - first).days // 7 + 1
        st.caption(f'Week {week_number} of this block · The first scheduled run on or after {proposed:%b %d} will use adaptive coaching. Rest days stay in place.')
        st.caption('Saving updates the plan and any enabled automatic Garmin sync. Previously sent targets are retained for unchanged workout types.')
        with st.container(horizontal=True):
            label = 'Save new start date' if start else ('Enable adaptive workouts' if proposed == today else 'Schedule adaptive workouts')
            if st.button(label, key='adaptive_toggle', disabled=start == proposed):
                block.update(adaptive=True, adaptive_start=proposed.isoformat())
                save_block(path, block)
                st.rerun()
            if start and st.button('Cancel scheduled start' if start > today else 'Use standard workouts', key='adaptive_cancel'):
                block['adaptive'] = False
                block.pop('adaptive_start', None)
                save_block(path, block)
                st.rerun()
    return start


def week_schedule(runs, today, goal, week, paused, switch=None, anchor=None, block=None):
    race_day = date.fromisoformat(goal['day'])
    daily = runs.groupby(runs.date.dt.date).distance_mi.sum()
    start, slots, phase = week['start'], week['miles'], week['phase']
    original = slots
    if block:
        slots = adjusted_slots(week, block)
        # A late upload can fill a missed date after its run was moved.
        for i in list(slots):
            d = start + timedelta(days=i)
            src = source_index(block,d)
            if (d >= today and d != race_day and src is not None and src != i
                    and start + timedelta(days=src) in daily and src not in slots):
                slots.pop(i)
    budget = sum(m for i, m in original.items() if start + timedelta(days=i) != race_day)
    budget -= sum(m for d, m in daily.items() if start <= d < start + timedelta(days=7) and d != race_day)
    # A midweek switch must not add another hard session after a standard one.
    first = min(original) if original else None
    standard_quality = (switch is not None and phase in ('Specific', 'Peak') and first is not None
                        and first != week['long_index'] and original[first] >= 5
                        and start + timedelta(days=first) < switch)
    rows = []
    for i in range(7):
        day = start + timedelta(days=i)
        if day > race_day:
            break
        miles = 0
        workout, note = 'Rest', 'No run scheduled'
        if day in daily:
            workout, miles, note = 'Completed', daily[day], 'Logged distance'
        elif day < today:
            workout, note = 'No run logged', 'Check sync if a run is missing'
        elif paused and start <= today:
            workout, note = 'Paused', 'Reassess after symptoms resolve'
        elif day == race_day:
            workout, miles, note = 'Race', slots[i], goal['name']
        elif block and day.isoformat() in block.get('away', []):
            workout, note = 'Time off', 'No run scheduled'
        elif block and day.isoformat() in block.get('skipped', []):
            workout, note = 'Skipped', 'Removed from this week'
        elif i in slots:
            src = source_index(block, day) if block else i
            miles = min(slots[i], max(0, budget))
            if miles < 1:
                miles = 0
                note = 'No additional mileage needed'
            else:
                budget -= miles
                workout, note = 'Easy', 'Conversational effort'
                if switch is not None and day >= switch:
                    workout = choose(week, src, miles, goal['event'], anchor is not None and not standard_quality)
                    zone, note = LIBRARY[workout]
                    if zone and anchor:
                        note += ' · ' + format_target(suggested(workout, anchor))
                elif src == week['long_index']:
                    workout, note = 'Long easy', 'Relaxed effort · practice race fueling'
                elif phase in ('Taper', 'Race week'):
                    note = 'Short and relaxed'
                elif phase in ('Specific', 'Peak') and src == first and miles >= 5:
                    workout = 'Marathon effort' if goal['event'] == 'Marathon' else 'Steady finish'
                    note = 'Easy warm-up and cool-down · 2 × 10 min controlled effort with 3 min easy between'
                if block and day.isoformat() in block.get('easy_dates', []):
                    workout, note = 'Easy', 'Reduced to conversational effort'
                if block and day.isoformat() in block.get('effort_dates', []):
                    note = note.split(' · ')[0] + ' · By effort, open target'
        rows.append({'Date': day.strftime('%a, %b %d'), 'Session': workout, 'Miles': round(miles, 1), 'Focus': note})
    return pd.DataFrame(rows)


def calendar_view(runs, today, goal, baseline, lighter, paused, directory, lifts, plans, synced, annotations, decision, forecast_cell=None):
    if baseline.empty:
        st.info('Sync recent runs to establish a starting week before building the plan.')
        return None
    path = directory / 'training_block.json'
    block = json.loads(path.read_text()) if path.exists() else {}
    if block.get('race') != goal['day'] or block.get('event') != goal['event']:
        block = default_block(runs, today, goal, baseline)
        save_block(path, block)
    week_picker = st.container()
    schedule_tab, watch_tab, paces_tab, block_tab, settings = st.tabs([
        'Calendar', 'Garmin workouts', 'Paces', 'Training block', 'Settings'])
    with settings, st.expander('Mileage and running days'):
        initial = st.number_input('Starting miles', min_value=1, value=block['initial'])
        peak = st.number_input('Peak mileage ceiling', min_value=1, value=block['peak'])
        days = st.multiselect('Running days', DAYS, default=block['days'], key='block_days')
        preferred = days.index(block['long_day']) if block['long_day'] in days else len(days) - 1
        long_day = st.selectbox('Long run day', days, index=preferred) if days else None
        changed_days = set(days) != set(block['days']) or long_day != block['long_day']
        locked = any(d >= today.isoformat() for d in block.get('locks',[]))
        if changed_days and locked:
            st.info('Unlock future dates before changing recurring running days or the long-run day.')
        if changed_days and block.get('moves'):
            st.warning('Changing recurring days resets individual moves and swaps. Skips and time off stay on their dates.')
        if st.button('Apply plan settings', disabled=changed_days and locked):
            if len(days) < 3 or peak < initial:
                st.error('Choose at least three days and a peak at or above the starting mileage.')
            else:
                if changed_days and block.get('moves'):
                    block.pop('moves')
                block.update(initial=initial, peak=peak, days=days, long_day=long_day)
                save_block(path, block)
        st.caption('The opening week blends a six-week weighted average with last week. Build weeks add up to 2 miles or 9%, whichever is smaller. Every fourth week eases back before the peak. These are adjustable planning assumptions.')
    if len(block['days']) < 3:
        st.info('Choose at least three available days above to preview a plan.')
        return None
    standard, reason = fitness(runs, annotations, today)
    profile_path = Path(directory) / 'athlete.json'
    profile = json.loads(profile_path.read_text()) if profile_path.exists() else {}
    estimate = personalized(runs, annotations, today, profile)
    anchor = estimate if estimate and profile.get('enabled') else standard
    with settings:
        switch = adaptive_controls(block, path, today)
    adaptive = switch is not None and today >= switch
    warning = effort_warning(runs, annotations, directory, today) if adaptive else None
    if warning:
        st.info(warning)
    weeks = build_block(block, today, baseline, lighter or bool(warning))
    def render(candidate):
        return [week_schedule(runs, today, goal, w, paused, switch, anchor, candidate) for w in weeks]
    schedules = render(block)
    effort_dates = {date.fromisoformat(d) for d in block.get('effort_dates', [])}
    save = lambda candidate: save_block(path, candidate)
    today_row = schedules[0].iloc[today.weekday()]
    if decision is not None:
        with decision.container(gap='xsmall'):
            if today_row.Miles:
                st.subheader(f'{today_row.Session} · {today_row.Miles:g} mi', anchor=False)
            else:
                st.subheader('Rest day' if today_row.Session == 'Rest' else today_row.Session, anchor=False)
            upcoming_rows = [(w['start'] + timedelta(days=i), row)
                             for w, frame in zip(weeks[:2], schedules[:2])
                             for i, row in enumerate(frame.itertuples())
                             if w['start'] + timedelta(days=i) > today and row.Miles > 0]
            if today_row.Session == 'Rest' and upcoming_rows:
                run_day, run = upcoming_rows[0]
                st.write(f'Next up · {run_day:%A} · {run.Session} · {run.Miles:g} mi')
            else:
                st.write(today_row.Focus)
    totals = [round(plan.Miles.sum(), 1) for plan in schedules]
    long_runs = [float(plan.loc[plan.Session.isin(['Long easy', 'Fast finish']), 'Miles'].sum()) for plan in schedules]
    dates = [w['start'] for w in weeks]
    phases = [w['phase'] for w in weeks]
    a, b, c = block_tab.columns(3)
    a.metric('This week', f'{totals[0]:.1f} mi')
    b.metric('Peak training week', f'{max(totals[:-1]):.1f} mi' if len(weeks)>1 else '—')
    c.metric('Longest planned run', f'{max(long_runs):.1f} mi')
    with week_picker:
        picker, status = st.columns([1, 1], vertical_alignment='bottom')
        selected = picker.selectbox('Training week', dates, format_func=lambda d: d.strftime('Week of %b %d, %Y'))
        if switch and switch > today:
            status.badge(f'Adaptive starts {switch:%b %d}', icon=':material/event:')
        else:
            status.badge('Adaptive workouts' if switch else 'Standard workouts', icon=':material/directions_run:')
    index = dates.index(selected)
    plan = schedules[index]
    done = plan.loc[plan.Session == 'Completed', 'Miles'].sum()
    with schedule_tab:
        st.write(f'**{phases[index]}** · {done:.1f} mi logged · {totals[index]-done:.1f} mi planned · {totals[index]:.1f} mi total')
        days_in_view = [selected + timedelta(days=i) for i in range(len(plan))]
        display = plan.rename(columns={'Session': 'Run', 'Focus': 'Run focus'}).copy()
        if switch:
            display['Plan'] = ['—' if d < today or d == date.fromisoformat(goal['day']) else
                               'Adaptive' if d >= switch else 'Standard' for d in days_in_view]
        for i,d in enumerate(days_in_view):
            if d.isoformat() in block.get('locks',[]):
                display.at[i,'Date'] += ' · Locked'
        display.insert(3, 'Strength', [day_label(lifts, d, plans) for d in days_in_view])
        st.dataframe(display, hide_index=True, column_config={
            'Miles': st.column_config.NumberColumn(width=65, format='%.1f'),
            'Date': st.column_config.TextColumn(width=107),
            'Strength': st.column_config.TextColumn(width=185),
            'Plan': st.column_config.TextColumn(width=88),
        }, alt='Daily runs, mileage and planned or logged strength sessions for the selected week.')
        if not synced:
            st.caption('Strength history awaits a Strava sync. Planned lifts are saved locally.')
        if not paused:
            calendar_editor(block, today, weeks, schedules, selected, lifts, plans, render, save)
            forecast_panel(forecast_cell, block, today, indexed(weeks, schedules), save)
        with st.expander('Schedule strength'):
            day = st.selectbox('Strength date', days_in_view, format_func=lambda d: d.strftime('%a, %b %d'),
                               index=days_in_view.index(today) if today in days_in_view else 0)
            choices = ['No lift', *FOCUS]
            focus = st.selectbox('Planned strength', choices, key=f'lift_{day}',
                                 index=choices.index(plans.get(day.isoformat(), 'No lift')))
            if st.button('Save strength plan'):
                schedule(directory, day, focus)
                st.rerun()
            st.caption('Choose No lift to remove a plan. Logged activities stay intact.')
    with watch_tab:
        workout_panel(directory, today, selected, dates, schedules, goal['event'], paused, anchor if switch else None, switch, effort_dates,
                      {d for d,r in indexed(weeks, schedules).items() if d>=today and r.Session in ('Rest','Time off','Skipped')})
    with paces_tab:
        previous, _ = fitness(runs, annotations, today - timedelta(weeks=4))
        paces(standard, reason, goal, previous, estimate, profile)
        if estimate:
            enabled = profile.get('enabled', False)
            st.caption('This setting changes suggested targets for adaptive workouts. Automatic Garmin delivery, if enabled, can use the new targets.')
            if st.button('Use standard paces' if enabled else 'Use personalized paces', key='pace_choice'):
                save_block(profile_path, {**profile, 'enabled': not enabled})
                st.rerun()
        with st.expander('Update Garmin threshold pace'):
            with st.form('threshold_pace'):
                value = st.text_input('Lactate threshold pace per mile (m:ss)',
                                      value=clock(profile['lt_seconds']) if estimate else '',
                                      placeholder='m:ss')
                if st.form_submit_button('Save threshold pace'):
                    minutes, _, seconds = value.strip().partition(':')
                    valid = (minutes.isdecimal() and len(minutes) <= 2 and len(seconds) == 2
                             and seconds.isdecimal() and int(seconds) < 60)
                    total = int(minutes)*60 + int(seconds) if valid else 0
                    if 180 <= total <= 1800:
                        save_block(profile_path, {**profile, 'lt_seconds': total})
                        st.rerun()
                    else:
                        st.error('Enter a pace between 3:00 and 30:00 per mile using m:ss.')
    with block_tab:
        st.subheader('Build to race day')
        chart = go.Figure()
        chart.add_bar(x=dates, y=totals, name='Weekly miles', customdata=phases,
                      marker_color=['#19856F' if p in ('Cutback', 'Recovery') else '#6177B6' if p in ('Taper', 'Race week') else '#3979AB' for p in phases],
                      hovertemplate='%{x|%b %d} · %{customdata}<br>%{y:.1f} mi<extra></extra>')
        chart.add_scatter(x=dates, y=long_runs, mode='lines+markers', name='Long run', line_color='#E28A35')
        chart.update_layout(height=310, margin=dict(t=15, b=10), legend=dict(orientation='h'), yaxis_title='Miles')
        st.plotly_chart(chart, alt='Weekly mileage and long run targets through race day.')
        st.caption('Race week includes the race. Future mileage adapts to completed weeks. Missed runs stay off the schedule. Fatigue, a recent race or multiple recovery flags can reduce this week.')
        with st.expander('All weeks through race day'):
            st.dataframe(pd.DataFrame({'Week of': dates, 'Phase': phases, 'Miles': totals, 'Long run (mi)': long_runs}), hide_index=True, alt='Weekly mileage and long runs through race day.')
    build_miles = [total for total, phase in zip(totals, phases) if phase not in ('Race week', 'Taper')]
    checks = {day: (session, miles, suggested(session, None if day in effort_dates else anchor))
              for day, (session, miles, _) in planned_runs(dates, schedules, today, goal['event']).items()
              if session in ('Benchmark', 'Marathon blocks', 'Marathon effort')}
    current = weeks[0]
    return totals[0], build_miles, dict(days=schedules[0], weekly=sum(current['miles'].values()) if current['phase'] != 'Race week' else None,
                                       recovery=current['phase']=='Recovery',
                                       long=current['miles'].get(current['long_index']), checks=checks)
