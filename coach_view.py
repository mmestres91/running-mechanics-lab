"""Coach overview and weekly planning controls."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from coaching import matched_efforts, next_run
from weather import cached_weather
from race_goal import goal_editor, race_focus, weekly_focus
from strength import day_label, minutes_text
from training_plan import readiness, calendar_view, race_evidence
from goal_outlook import show_outlook
from marathon_view import marathon_view


def weekly_chart(weeks, baseline):
    history = weeks.tail(12)
    fig = go.Figure()
    fig.add_bar(x=history.index[:-1], y=history.iloc[:-1], name='Completed week',
                hovertemplate='Week of %{x|%b %d}<br>%{y:.1f} mi<extra></extra>')
    fig.add_bar(x=history.index[-1:], y=history.iloc[-1:], name='This week',
                marker_pattern_shape='/', hovertemplate='So far · %{y:.1f} mi<extra></extra>')
    if not baseline.empty:
        fig.add_hline(y=baseline.median(), line_dash='dot', line_color='#8294A6',
                      annotation_text=f'Median {baseline.median():.1f} mi')
    fig.update_layout(height=300, margin=dict(t=25, b=10, l=10, r=10),
                      yaxis_title='Miles', legend=dict(orientation='h', y=-.23))
    fig.update_xaxes(tickformat='%b %d', type='date')
    st.plotly_chart(fig, alt="Weekly distance with the current partial week marked separately.")


def render_coach(runs, today, annotations, weeks, recent, baseline, recovery, pace_label, directory, calendar, race_view, pace, lifts, plans, synced, marathon_tab, checkpoints, reviews, goal_tab, forecast_cell=None):
    cutoff = pd.Timestamp(today) + pd.Timedelta(days=1)
    logged = runs[runs.date < cutoff].sort_values('date')
    if logged.empty:
        st.info('Import activities dated today or earlier to build your training history.')
        return
    last = logged.iloc[-1]
    recent_runs = logged[logged.date >= cutoff - pd.Timedelta(days=7)]
    race_ids = {key for key, note in annotations.items() if note.get('is_race')}
    with goal_tab:
        goal = goal_editor(directory, today)
    if goal and goal['day'] >= today.isoformat():
        action, banner = st.columns([1.08, 1], vertical_alignment='center')
    else:
        action, banner = st.container(), st.container()
    with goal_tab:
        days_left = race_focus(goal, today, logged, race_ids, pace_label, banner)
    with action:
        with st.container(border=True, gap='xsmall'):
            st.badge(f"{today:%A, %b %d}", icon=":material/directions_run:", color="primary")
            decision = st.empty()
            feeling = st.segmented_control('How do you feel today?', ['Fresh', 'Normal', 'Tired or sore', 'Pain or illness'],
                                           key=f'feeling_{today}')
            headline, advice = next_run(logged, today, recent, baseline, recovery, feeling, race_ids)
            with decision.container(gap='xsmall'):
                st.subheader(headline, anchor=False)
                st.write(advice)
            details = [last.date.strftime('%b %d')]
            if last.surface not in ('generic', 'unknown'):
                details.append(last.surface.replace('_', ' '))
            if pd.notna(last.distance_mi):
                details.append(f'{last.distance_mi:.1f} mi')
            if pd.notna(last.pace_min_mi):
                details.append(f'{pace_label(last.pace_min_mi * 60)}/mi')
            if pd.notna(last.hr_bpm):
                details.append(f'{last.hr_bpm:.0f} bpm')
            st.caption('Last run  ·  ' + '  ·  '.join(details))

    pairs = matched_efforts(logged, annotations, today)
    disrupted = feeling in ('Tired or sore', 'Pain or illness') or sum(item['flag'] for item in recovery.values()) >= 2
    lighter = disrupted or headline == 'Make recovery the priority'
    plan_info = None
    scheduled = None
    if days_left is not None:
        if goal['event'] != 'Marathon':
            with marathon_tab:
                readiness(logged, race_ids, goal, today, baseline, pairs)
        with calendar:
            calendar_data = calendar_view(logged, today, goal, baseline, lighter, feeling == 'Pain or illness',
                                      directory, lifts, plans, synced, annotations,
                                      decision if headline == 'Run easy and check your effort' and not baseline.empty else None, forecast_cell)
        scheduled, build_miles, plan_info = calendar_data or (None, [], None)
        with race_view:
            endurance_runs = logged.loc[logged.date >= cutoff - pd.Timedelta(days=42)]
            show_outlook(goal, race_evidence(logged, race_ids, goal, today), endurance_runs.distance_mi.max(),
                         baseline, today, pace_label, directory, logged, race_ids, build_miles,
                         feeling == 'Pain or illness', pairs, lifts, synced, recovery, annotations)
    else:
        for panel in (calendar, race_view, action):
            panel.info('Set a future race in Race → Goal & splits to build your plan.')
    with marathon_tab:
        marathon_view(logged, annotations, goal, today, directory, lifts, synced, plan_info, pairs,
                      lighter, feeling == 'Pain or illness', days_left, checkpoints, reviews)
    start = weeks.index[-1].date()
    current_lifts = lifts[lifts.Date.dt.date.between(start, today)]
    with st.container(border=True, gap='small'):
        left, right = st.columns([1.6, 1], vertical_alignment='center')
        logged_miles = weeks.iloc[-1]
        left.subheader('This week', anchor=False)
        if plan_info and plan_info['weekly'] and scheduled is not None and abs(plan_info['weekly'] - scheduled) >= .1 and feeling != 'Pain or illness':
            left.caption(f"Original plan · {plan_info['weekly']:.1f} mi. The total below reflects logged and remaining runs.")
        if scheduled and scheduled > 0 and feeling != 'Pain or illness':
            left.progress(min(1., float(logged_miles / scheduled)),
                          text=f'**{logged_miles:.1f} of {scheduled:.1f} mi** · {max(0., scheduled - logged_miles):.1f} mi remaining')
        else:
            left.write(f'**{logged_miles:.1f} mi** logged since Monday')
        unit = 'session' if len(current_lifts) == 1 else 'sessions'
        if synced:
            right.write(f'**Strength** · {minutes_text(current_lifts)} · {len(current_lifts)} {unit}')
        else:
            right.caption('Connect Strava in the sidebar for strength history.')
        strength_today = day_label(lifts, today, plans)
        if strength_today != '—':
            right.caption(f'Today · {strength_today}')
        if plan_info:
            strip = st.grid(7, min_column_width=102, gap='xsmall')
            for i, row in enumerate(plan_info['days'].itertuples()):
                with strip.cell():
                    if i == today.weekday():
                        st.badge('Today', color='primary')
                    else:
                        st.caption(row.Date.split(',')[0])
                    st.markdown(f'**{row.Miles:g} mi**' if row.Miles else '—')
                    st.caption({'No run logged': 'No run', 'Completed': 'Logged'}.get(row.Session, row.Session))
    recovery_line = st.container()
    with st.expander('Last 7 days and typical mileage'):
        tiles = st.grid(4, min_column_width=155)
        a, b, c, d = [tiles.cell() for _ in range(4)]
        a.metric('Last 7 days', f'{recent:.1f} mi')
        b.metric('Running days', f'{recent_runs.date.dt.normalize().nunique()} of 7')
        c.metric('Longest run', f'{recent_runs.distance_mi.max():.1f} mi' if recent_runs.distance_mi.notna().any() else '—')
        d.metric('Typical week', f'{baseline.median():.1f} mi' if not baseline.empty else '—')
    with calendar:
        with st.expander('Weekly volume and mileage calculator'):
            chart, plan = st.columns([1.65, 1])
    with chart:
        st.subheader('Weekly volume')
        weekly_chart(weeks, baseline)
    with plan:
        st.subheader('Plan this week')
        current = weeks.iloc[-1]
        st.write(f'**{current:.1f} miles** logged since Monday.')
        taper = days_left is not None and days_left <= (21 if goal['event'] == 'Marathon' else 10)
        if feeling == 'Pain or illness':
            st.write('Pause the mileage plan and reassess after symptoms resolve.')
        elif days_left is not None:
            st.write(weekly_focus(goal['event'], days_left, lighter or headline == 'Make recovery the priority'))
        elif not baseline.empty:
            if lighter:
                st.write('Plan a lighter week. Keep the next session easy and reassess before scheduling intensity.')
            else:
                st.write('Maintain your usual volume. Space demanding sessions between easy days.')
        if scheduled is not None and feeling != 'Pain or illness':
            st.caption(f'Calendar · {scheduled:.1f} mi total, including {max(0, scheduled - current):.1f} mi remaining.')
        elif not baseline.empty and not taper and feeling != 'Pain or illness':
            reference = baseline.quantile(.25) if lighter else baseline.median()
            st.caption(f'Planning reference · {reference:.1f} mi for the week, based on your recent history. Adjust for how you feel.')
        extra = st.number_input('Miles still planned this week', min_value=0.0, step=0.5, value=None,
                                placeholder='Enter remaining miles', key=f'planned_{weeks.index[-1].date()}')
        if not baseline.empty:
            low, high = baseline.quantile([.25, .75])
            st.caption(f'Usual range · {low:.1f}–{high:.1f} mi across {len(baseline)} completed weeks')
        if extra is not None:
            total = current + extra
            st.metric('Projected week', f'{total:.1f} mi')
            if scheduled is not None:
                st.caption(f'{total - scheduled:+.1f} mi compared with your calendar.')
            elif not baseline.empty:
                if total > high:
                    st.write(f'{total - high:.1f} mi above your usual range. Review the longest run and hard sessions before committing.')
                elif total < low:
                    st.write('Below your usual range. A lighter week can be intentional.')
                else:
                    st.write('Within your usual range. Consider intensity and recovery alongside distance.')
        st.caption('All imported runs count here. Analysis filters apply to the detailed views.')

    signals = []
    for key, label, unit in [('rhr','Resting HR',' bpm'), ('hrv','HRV',' ms'), ('sleep','Sleep','/100')]:
        item = recovery.get(key)
        if item:
            flag = (' ↑' if key=='rhr' else ' ↓') if item['flag'] else ''
            signals.append(f"{label} **{item['median']:.0f}{unit}{flag}**")
    if signals:
        recovery_line.write('**Recovery** · ' + ' · '.join(signals) + ' · Seven-day medians')
    else:
        recovery_line.caption('Visit Recovery to sync Garmin readings.')
    with pace:
        st.subheader('Is the same pace getting easier?', anchor=False)
        result_slot = st.container()
        comparison = st.expander('Compare similar efforts and weather')
        with comparison:
            similar_weather = st.toggle('Match outdoor conditions')
            if similar_weather:
                st.caption('Pairs need temperatures within 8°F, humidity within 15 percentage points and wind within 5 mph. Fetch weather in Matched runs.')
            if similar_weather:
                pairs = matched_efforts(logged, annotations, today, cached_weather(directory))
        if len(pairs) < 3:
            result_slot.write(f'{len(pairs)} matched pairs. Repeat a familiar steady route at a similar pace to build a comparison. Three pairs are needed for a trend.')
        else:
            change = pairs['Change (bpm)'].median()
            direction = 'lower' if change < 0 else 'higher'
            result = f'{abs(change):.0f} bpm {direction}' if change else 'unchanged'
            result_slot.write(f'Across **{len(pairs)} pairs**, your median heart-rate change was **{result}** at a similar pace.')
        with comparison:
            st.write('The latest 28 days are paired with the preceding 28. Each earlier run is used once. Matches require the same subtype, at least 20 minutes, pace within 15 seconds per mile, distance within 1.1 miles and climbing within 3 m/mi. Indoor runs can lack elevation. Tagged races are excluded.')
            if not pairs.empty:
                for col in ['Recent pace', 'Earlier pace']:
                    pairs[col] = pairs[col].mul(60).map(pace_label)
                st.dataframe(pairs, hide_index=True, alt='Paired runs with similar pace, distance and climbing.')


def show_intensity(runs, histograms, today, cutoffs, pace_label):
    st.subheader('Time at pace')
    days = st.radio('Training window', [7, 28, 42], format_func=lambda n: f'{n} days', horizontal=True)
    window = runs[runs.date.dt.date.between(today - pd.Timedelta(days=days - 1), today)]
    totals = [0., 0., 0.]
    for run_id in window.id:
        for seconds_per_mile, seconds in histograms.get(run_id, {}).items():
            index = 0 if seconds_per_mile >= cutoffs[3] else 1 if seconds_per_mile >= cutoffs[2] else 2
            totals[index] += seconds
    if not sum(totals):
        st.info('No moving samples in this window.')
        return
    for col, name, seconds in zip(st.columns(3), ['Easy pace · Z1–2', 'Moderate pace · Z3', 'Hard pace · Z4–6'], totals):
        col.metric(name, f'{seconds / sum(totals):.0%}')
        col.progress(seconds / sum(totals))
        col.caption(f'{seconds / 60:.0f} minutes')
    st.caption(f'All runs · Pace boundaries {pace_label(cutoffs[3])} and {pace_label(cutoffs[2])}/mi. These are speed bands. Hills, heat and walking can change effort. Gaps over 10 seconds are skipped.')


def show_durability(records):
    from performance import split_metrics
    st.subheader('Cardiac drift and durability')
    splits, drift = split_metrics(records)
    if splits.empty:
        st.info('This comparison needs 30 minutes of moving samples with recorded metrics.')
        return
    if drift is None:
        st.caption('Heart-rate drift is hidden when speed differs by over 5% between halves or heart-rate coverage is low.')
    else:
        st.metric('Heart-rate change at similar speed', f'{drift:+.1f}%')
    st.dataframe(splits.round(2), hide_index=True, alt='First and second half mechanics after warm-up.')
    st.caption('After a 10-minute warm-up, the remaining moving time is split evenly. Each metric needs 80% coverage in both halves. Compare steady runs on similar terrain. Intervals and hills can change these values.')


def show_races(runs, annotations):
    from performance import race_estimates
    st.subheader('Race estimates')
    races = runs[runs.id.isin([k for k, v in annotations.items() if v.get('is_race')])
                 & runs.distance_mi.gt(0) & runs.elapsed_seconds.gt(0)].sort_values('date', ascending=False)
    if races.empty:
        st.info('Tag a race with recorded elapsed time in Run detail or sync Strava to estimate race times.')
        return
    labels = {r.id: f"{r.date:%b %d, %Y} · {annotations[r.id].get('name') or 'Race'} · {r.distance_mi:.2f} mi"
              for r in races.itertuples()}
    key = st.selectbox('Reference race', list(labels), format_func=labels.get)
    race = races[races.id == key].iloc[0]
    st.dataframe(race_estimates(race.distance_mi, race.elapsed_seconds), hide_index=True, alt='Estimated finish times from the selected race.')
    st.caption('Riegel estimates use elapsed time and recorded distance with exponent 1.06. The range varies the exponent from 1.04 to 1.10 and shows model sensitivity. Longer distances depend on endurance and preparation.')


def show_equipment(runs, annotations, pace_label):
    st.subheader('Shoes and routes')
    labeled = runs.copy()
    for field in ('shoe', 'route'):
        labeled[field] = labeled.id.map(lambda key: annotations.get(key, {}).get(field, ''))
    shoes = labeled[labeled.shoe != '']
    if shoes.empty:
        st.info('Sync Strava or add shoes in Run detail to see mileage and mechanics by shoe.')
    else:
        distances = shoes.groupby('shoe').distance_mi.sum()
        st.caption('Mileage counts all tagged FIT runs in your local history.')
        st.dataframe(distances.sort_values(ascending=False).round(1).rename('Total miles').rename_axis('Shoe').reset_index(), hide_index=True, alt='Total logged miles by shoe.')
    for field, label in [('shoe', 'Shoe'), ('route', 'Route')]:
        tagged = labeled[labeled[field] != '']
        if tagged.empty:
            if field == 'route':
                st.caption('Use the same route label in Run detail for repeat runs on a familiar course.')
            continue
        st.write(f'**{label} comparisons by pace zone and subtype**')
        summary = tagged.groupby([field, 'pace_zone', 'surface']).agg(
            Runs=('id', 'size'), Pace=('pace_min_mi', 'median'), HR=('hr_bpm', 'median'),
            Cadence=('cadence_spm', 'median'), GCT=('gct_ms', 'median'), Stride=('step_m', 'median'))
        summary['Pace'] = summary.Pace.map(lambda pace: pace_label(pace * 60))
        st.dataframe(summary.rename_axis([label, 'Zone', 'Subtype']).reset_index().round(2), hide_index=True, alt='Mechanics grouped by equipment or route, pace zone and subtype.')
