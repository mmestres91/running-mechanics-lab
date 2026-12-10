import os
from math import ceil, floor
from datetime import date,timedelta
from html import escape
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from mechanics import (
    METRICS, load, store, decode, matched_comparison,
    load_run_annotations, save_run_annotation, weekly_mileage,
)
from phase_view import report
from coach_view import render_coach, show_durability, show_equipment, show_intensity, show_races
from performance import pace_histogram, repeat_routes
from garmin_sync import sync
from recovery import FIELDS, recovery_trends, sync_recovery
from weather import cached_weather, fetch_weather, weather_label
from strength import FOCUS, history, schedule, strength_log, strength_summary
from strava_sync import strava_panel, imported_runs
from connections import restore, remember, forget_connections, sync_step, sync_lock

DATA=Path(os.getenv('RUNNING_DATA_DIR','data')); DATA.mkdir(parents=True,exist_ok=True)
st.set_page_config(page_title='Running Mechanics Lab', page_icon=':material/directions_run:', layout='wide',
                   initial_sidebar_state='collapsed' if any(DATA.glob('*.fit')) else 'auto')
st.title(':primary[:material/directions_run:] Running Mechanics Lab', anchor=False)
today = pd.Timestamp.now(tz='America/New_York').date()
saved = restore(DATA)
sync_panel = st.sidebar.expander('Automatic sync', expanded=not saved)
with sync_panel:
    st.caption('Saved connections sync on open. You can connect Strava independently of Garmin.')
    if saved:
        providers = ' + '.join(name.title() for name in saved)
        st.success(f'{providers} · On · Saved in macOS Keychain')
        if st.button('Turn off and forget connections'):
            try:
                with sync_lock():
                    forget_connections(DATA)
                st.session_state.saved_connections = {}
                for field in ('strava_token', 'strava_session', 'strava_result', 'strava_attempted',
                              'strava_auth', 'strava_pending', 'sync_started'):
                    st.session_state.pop(field, None)
                st.rerun()
            except Exception:
                st.error('Could not remove the Keychain entry.')
    automatic = bool(saved) and (st.button('Sync now') or not st.session_state.get('sync_started'))
    if automatic:
        st.session_state.sync_started = True
    if automatic and saved.get('garmin'):
        with st.spinner('Updating Garmin…'):
            updates = sync_step('Garmin', lambda: sync(saved['garmin'], DATA, today - timedelta(days=90), today, 2000))
            if updates is not None:
                st.caption(f'{updates[0]} new runs · {len(updates[1])} download failures')
            readings = sync_step('Garmin recovery', lambda: sync_recovery(saved['garmin'], DATA, today))
            if readings:
                st.caption(f'{readings[0]} recovery readings updated')
                if readings[1] or readings[2]:
                    st.warning('Some recovery data was unavailable. Check Recovery.')
with st.sidebar.expander('Garmin sync & file import', expanded=not any(DATA.glob('*.fit'))):
    key=saved.get('garmin') or st.text_input('Garmin Personal API key',type='password',help='Used only to authenticate directly with Garmin. Leave blank if GARMIN_API_KEY is set.') or os.getenv('GARMIN_API_KEY','')
    start=st.date_input('Sync from',date.today()-timedelta(days=90)); end=st.date_input('Sync to',date.today())
    cap=st.number_input('Maximum activities to inspect',1,2000,100)
    if st.button('Sync Garmin',disabled=not key or start>end):
        msg=st.empty()
        try:
            count,errors=sync(key,DATA,start,end,int(cap),msg.info)
            msg.success(f'Downloaded {count} activities'); st.caption(f'{len(errors)} failed; retry sync if needed')
            for e in errors: st.warning(e)
        except Exception as e: msg.error(f'Sync failed ({type(e).__name__}). Check key, network and dates.')
    uploads=st.file_uploader('Or import original FIT / ZIP',type=['fit','zip'],accept_multiple_files=True)
    if st.button('Import files',disabled=not uploads):
        for u in uploads:
            try: store(u.getvalue(),DATA); st.success(f'Imported {u.name}')
            except Exception as e: st.warning(f'{u.name}: {type(e).__name__}')
    st.caption('Files stay on this computer. Do not commit data or credentials.')
@st.cache_data(show_spinner='Decoding activities…')
def cached_load(directory,signature):
    """Include FIT session peaks, effort and threshold settings."""
    runs, errors = load(directory, summarize_records=pace_histogram)
    routes = repeat_routes(runs) if 'route_sample' in runs else {}
    return runs.drop(columns=['route_sample'], errors='ignore'), errors, routes
signature=tuple((p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in sorted(DATA.glob('*.fit')))
df, errors, routes = cached_load(str(DATA),signature)
if errors:
    with st.expander(f'{len(errors)} unreadable FIT files'): st.write(errors)
if df.empty:
    st.info('No running data yet. Sync with your Garmin Personal API key, or upload an original activity FIT/ZIP from Garmin Connect. No synthetic data is displayed.')
    st.stop()
strava_panel(DATA, df, automatic and 'strava' in saved)
with sync_panel:
    if not saved.get('garmin'):
        if key and st.button('Enable Garmin and weather sync'):
            try:
                remember(DATA, 'garmin', key)
                st.session_state.sync_started = False
                st.rerun()
            except Exception:
                st.error('Could not save Garmin in macOS Keychain. Manual sync remains available.')
    if key or saved.get('garmin'):
        st.caption('Garmin auto-sync includes recovery and weather. Open-Meteo receives rounded locations and date ranges.')
    if automatic and saved.get('garmin'):
        added = sync_step('Weather', lambda: fetch_weather(DATA, df))
        if added is not None:
            st.caption(f'{added} new weather records')
filters = st.sidebar.expander('Run analysis filters', icon=':material/tune:')
filters.caption('Applies to matched runs, charts and activity details. Coaching uses your full history.')
# Convert UTC timestamp to user's local analysis date; retain original timestamp for ordering.
weather_runs = df[['id', 'date', 'weather_cell']].copy()
histograms = df.set_index('id').pace_seconds.to_dict()
df = df.drop(columns=['weather_cell', 'pace_seconds'])
df['date']=df.date.dt.tz_convert('America/New_York').dt.tz_localize(None)
def pace_label(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    return f'{minutes}:{seconds:02d}'


annotations = imported_runs(DATA)
for run_id, local in load_run_annotations(DATA).items():
    annotations.setdefault(run_id, {}).update(local)
for run_id, route_label in routes.items():
    if not annotations.get(run_id, {}).get('route'):
        annotations.setdefault(run_id, {})['route'] = route_label
coach, calendar, race_hub, performance, health, activities = st.tabs([
    'Today', 'Training plan', 'Race', 'Performance', 'Recovery', 'Activities',
])
with race_hub:
    marathon_tab, race_view, checkpoints, reviews, goal_tab = st.tabs([
        'Readiness', 'Forecast', 'Benchmarks', 'Weekly review', 'Goal & splits',
    ])
with performance:
    pace, trend, compare, training = st.tabs([
        'Matched runs', 'Trends', 'Before / after', 'Training insights',
    ])
with activities:
    detail, lifting, export = st.tabs(['Run detail', 'Strength', 'Export & quality'])
workouts, synced = history(DATA)
lifts = workouts[workouts.Focus.isin(FOCUS)]
plans = schedule(DATA)
with lifting:
    strength_log(DATA, workouts, synced)
with training:
    st.subheader('Weekly mileage')
    weeks, recent_miles, baseline = weekly_mileage(df, today)
    this_week, last_seven, planning = st.columns(3)
    this_week.metric('This week', f'{weeks.iloc[-1]:.1f} mi')
    last_seven.metric('Last 7 days', f'{recent_miles:.1f} mi')
    if baseline.empty:
        planning.metric('Weekly planning range', '—')
        st.info('The planning range needs at least four recent completed weeks with logged runs and a run within the last 14 days.')
    else:
        lower, upper = baseline.quantile([0.25, 0.75])
        usual = baseline.median()
        planning.metric('Weekly planning range', f'{lower:.1f}–{upper:.1f} mi')
        st.caption(f'Typical week: {usual:.1f} mi. The range is the middle half of your last {len(baseline)} completed weeks. Weeks with no imported runs count as zero.')
with health:
    strength_summary(lifts, synced, today)
    st.subheader('Garmin recovery')
    if st.button('Sync 35 days of recovery', disabled=not key):
        try:
            with st.spinner('Reading Garmin recovery summaries…'):
                count, missing, rhr_issue = sync_recovery(key, DATA, today)
            if rhr_issue:
                st.warning(rhr_issue)
            if count:
                st.success(f'Saved {count} readings locally.')
            if missing:
                st.warning('Some Garmin summaries were unavailable for ' + ', '.join(missing) + '.')
        except Exception as exc:
            st.error(f'Recovery sync failed ({type(exc).__name__}). Check your Garmin key and access.')
    recovery = recovery_trends(DATA, today)
    if not recovery:
        st.caption('Enter your Garmin Personal API key in the sidebar and sync to compare resting heart rate, overnight HRV and sleep score.')
    else:
        for column, (metric, label) in zip(st.columns(3), FIELDS.items()):
            reading = recovery.get(metric)
            if not reading:
                column.metric(label, '—')
                continue
            column.metric(label, f"{reading['median']:.1f}")
            column.caption(f"{reading['days']} of 7 days · Latest {reading['latest']:%b %d}")
            if reading['baseline'] is not None:
                column.caption(f"Prior 28-day median · {reading['baseline']:.1f}")
            if reading['flag']:
                column.write('Above usual' if metric == 'rhr' else 'Below usual')
        if sum(item['flag'] for item in recovery.values()) >= 2:
            st.warning('Several recovery measures have shifted. Consider holding off on adding miles and review how you feel before your next hard run.')
        st.caption('Seven-day medians are compared with the prior 28 days. Flags indicate resting heart rate above the 75th percentile or HRV or sleep score below the 25th. Comparisons require 4 recent and 14 earlier readings, with one today or yesterday.')
    st.subheader('Running and strength by week', anchor=False)
    log = df.loc[df.date.dt.date <= today].set_index('date').resample('W-MON', closed='left', label='left')
    summary = log.agg({'distance_mi': 'sum', 'duration_min': 'sum', 'id': 'size'})
    summary['Longest run'] = log.distance_mi.max()
    summary.columns = ['Miles', 'Minutes', 'Runs', 'Longest run (mi)']
    summary.index = summary.index.date
    if synced:
        strength_weeks = lifts.set_index('Date').resample('W-MON', closed='left', label='left')
        counts = strength_weeks.size()
        times = strength_weeks.Minutes.sum(min_count=1)
        counts.index = counts.index.date
        times.index = times.index.date
        summary = summary.reindex(sorted(set(summary.index) | set(counts.index)), fill_value=0)
        summary['Lifts'] = counts.reindex(summary.index, fill_value=0)
        summary['Lift min'] = times.reindex(summary.index, fill_value=0)
        summary['Total min'] = summary['Minutes'] + summary['Lift min']
    st.dataframe(summary.tail(12).iloc[::-1].round(1), alt='Weekly running mileage and recorded training time, including synced strength sessions.')
    st.caption('Weeks start Monday. Mileage includes runs and races only. Minutes use recorded durations. Overlapping entries can inflate total time. The planning range reflects logged history and does not measure training load or predict injury.')

outdoor_cells = weather_runs.sort_values('date').weather_cell.dropna()
with coach:
    render_coach(df, today, annotations, weeks, recent_miles, baseline, recovery, pace_label, DATA,
                 calendar, race_view, pace, lifts, plans, synced, marathon_tab, checkpoints, reviews, goal_tab,
                 outdoor_cells.iloc[-1] if not outdoor_cells.empty else None)
with goal_tab:
    show_races(df, annotations)

lo,hi=df.date.min().date(),df.date.max().date()
period=filters.date_input('Activity dates',(lo,hi),min_value=lo,max_value=hi)
if len(period)!=2: st.stop()
surfaces=filters.multiselect('Garmin activity subtype',sorted(df.surface.unique()),default=sorted(df.surface.unique()))
def pace_seconds(value):
    minutes, separator, seconds = value.strip().partition(':')
    if not separator or not minutes.isdecimal() or len(seconds) != 2 or not seconds.isdecimal():
        raise ValueError('Enter pace as m:ss per mile.')
    total = int(minutes) * 60 + int(seconds)
    if int(seconds) >= 60 or total <= 0:
        raise ValueError('Enter pace as m:ss per mile.')
    return total


default_cutoffs = ('6:08', '6:31', '6:58', '7:45', '9:01')
with st.sidebar.expander('Pace zone cutoffs'):
    st.caption('Defaults from your Strava 20:01 5K profile. Edits apply to this session.')
    cutoff_text = [
        st.text_input(f'Z{6-i} / Z{5-i} cutoff (min/mi)', default)
        for i, default in enumerate(default_cutoffs)
    ]
try:
    cutoffs = [pace_seconds(value) for value in cutoff_text]
    if sorted(set(cutoffs)) != cutoffs:
        raise ValueError('Zone cutoffs must increase from fastest to slowest.')
except ValueError as exc:
    st.error(str(exc))
    st.stop()

zone_names = ['Z6', 'Z5', 'Z4', 'Z3', 'Z2', 'Z1']
cutoff_labels = [pace_label(limit) for limit in cutoffs]
zone_ranges = [
    f'< {cutoff_labels[0]}',
    *(f'{fast}–{slow}' for fast, slow in zip(cutoff_labels, cutoff_labels[1:])),
    f'> {cutoff_labels[-1]}',
]
zone_labels = dict(zip(zone_names, zone_ranges))
zone = filters.selectbox(
    'Average pace zone', ['All zones', *reversed(zone_names)],
    format_func=lambda name: f'{name} · {zone_labels[name]}/mi' if name in zone_labels else name,
)
pace_lo = filters.text_input('Fastest pace (min/mi)', '5:00' if zone == 'All zones' else '', key=f'fastest_{zone}')
pace_hi = filters.text_input('Slowest pace (min/mi)', '15:00' if zone == 'All zones' else '', key=f'slowest_{zone}')
try:
    fastest = pace_seconds(pace_lo) if pace_lo.strip() else 0
    slowest = pace_seconds(pace_hi) if pace_hi.strip() else float('inf')
    if fastest > slowest:
        raise ValueError('Fastest pace must be less than or equal to slowest pace.')
except ValueError as exc:
    st.error(str(exc))
    st.stop()

max_climb=filters.number_input('Max ascent per mile (m; 0 = no limit)',min_value=0.0,value=0.0,step=5.0)
pace_secs = df.pace_min_mi * 60
# Shared cutoffs start the slower zone, except the Z2 / Z1 cutoff belongs to Z2.
zone_boundaries = [pace_secs < cutoff for cutoff in cutoffs[:-1]]
zone_boundaries.append(pace_secs <= cutoffs[-1])
df['pace_zone'] = pd.Series(zone_names[-1], index=df.index).where(pace_secs.notna())
for name, in_zone in reversed(list(zip(zone_names, zone_boundaries))):
    df.loc[in_zone, 'pace_zone'] = name
with training:
    show_intensity(df, histograms, today, cutoffs, pace_label)
    show_equipment(df, annotations, pace_label)
f = df[df.date.dt.date.between(*period) & df.surface.isin(surfaces) & pace_secs.between(fastest, slowest)].copy()
if zone != 'All zones':
    f = f[f.pace_zone == zone]
if max_climb>0: f=f[(f.ascent_m/f.distance_mi)<=max_climb]
if f.empty: st.warning('No runs match filters. Widen the dates, pace or terrain selection.'); st.stop()
def matching_summary(f):
    cols = st.columns(4)
    cols[0].metric('Matching runs', len(f))
    cols[1].metric('Distance', f'{f.distance_mi.sum():.1f} mi')
    cols[2].metric('Median cadence', f'{f.cadence_spm.median():.1f} spm' if f.cadence_spm.notna().any() else '—')
    cols[3].metric('Median GCT', f'{f.gct_ms.median():.0f} ms' if f.gct_ms.notna().any() else '—')


def add_metric_trend(fig, rows, metric, subtype=None, color=None):
    ordered = rows.sort_values('date', kind='stable')
    values = ordered[metric]
    markers = dict(color=color)
    hover = dict(hovertemplate='%{x|%b %d, %Y}<br>%{y:.2f}')
    if subtype is not None:
        markers.update(
            symbol=['star' if race else 'circle' for race in ordered.is_race],
            size=[14 if race else 7 for race in ordered.is_race],
            opacity=0.8,
        )
        hover = dict(customdata=ordered[RUN_HOVER_COLUMNS], hovertemplate=run_hover_template(metric))
    fig.add_scatter(
        x=ordered.date, y=values, mode='markers',
        name=subtype or 'Activity', legendgroup=subtype,
        marker=markers, **hover,
    )
    fig.add_scatter(
        x=ordered.date, y=values.rolling(5, min_periods=2).median(),
        mode='lines+markers' if subtype else 'lines',
        name=f'{subtype} · 5-run median' if subtype else '5-run median',
        legendgroup=subtype, showlegend=subtype is None,
        line=dict(color=color), marker=dict(size=4),
        hovertemplate='%{x|%b %d, %Y}<br>%{y:.2f}',
    )


RUN_HOVER_COLUMNS = ['hover_name', 'date', 'surface', 'distance_mi', 'pace_display', 'weather', 'is_race']


def run_hover_template(metric):
    return (
        '<b>%{customdata[0]}</b><br>'
        '%{customdata[1]|%b %d, %Y} · %{customdata[2]}<br>'
        '%{customdata[3]:.2f} mi · %{customdata[4]}/mi<br>'
        '%{customdata[5]}'
        f'{METRICS[metric]}: %{{y:.2f}}<extra></extra>'
    )


with trend:
    matching_summary(f)
    st.caption('Each point is one activity; rolling median uses the last five matching runs. Missing fields are not treated as zero.')
    selected=st.multiselect('Mechanics metrics',list(METRICS),default=['hr_bpm','cadence_spm'],format_func=METRICS.get)
    for m in selected:
        v=f[['date',m]].dropna()
        if v.empty: st.caption(f'{METRICS[m]}: not recorded'); continue
        fig = go.Figure()
        add_metric_trend(fig, v, m)
        fig.update_layout(title=METRICS[m], height=300, margin=dict(t=45, b=10))
        st.plotly_chart(fig, alt=f'{METRICS[m]} by activity date with a five-run rolling median.')
with pace:
    conditions = cached_weather(DATA)
    eligible = weather_runs[weather_runs.id.isin(f.id) & weather_runs.weather_cell.notna()]
    pending = eligible[~eligible.id.isin(conditions)]
    chart_area = st.container()
    weather_tools = st.container()
    with weather_tools.expander('Outdoor weather'):
        st.caption('Hourly estimates from [Open-Meteo](https://open-meteo.com/) use the nearest hour to the start. Fetching sends coordinates rounded to 0.1° and date ranges. Results are saved locally.')
        if st.button(f'Fetch weather for {len(pending)} runs', disabled=pending.empty):
            try:
                with st.spinner('Fetching outdoor conditions…'):
                    count = fetch_weather(DATA, pending)
                st.success(f'Saved weather for {count} runs.')
            except (OSError, ValueError, KeyError, TypeError):
                st.warning('Weather lookup was interrupted. Retry to fill missing runs.')
            conditions = cached_weather(DATA)
        st.caption(f'{eligible.id.isin(conditions).sum()} of {len(eligible)} matched GPS runs have weather. Indoor runs are excluded from lookup.')
    weather_matches = f
    temperatures = f.id.map({key: value[0] for key, value in conditions.items()})
    if temperatures.notna().any() and weather_tools.toggle('Compare runs by outdoor temperature'):
        low = floor(temperatures.min())
        high = max(low + 1, ceil(temperatures.max()))
        limits = weather_tools.slider('Temperature at start (°F)', low, high, (low, high))
        weather_matches = f[temperatures.between(*limits)]
        st.caption('Both charts include only runs with weather in this range.')
    with chart_area:
        metric_picker, zone_picker = st.columns([1, 1.5], vertical_alignment='bottom')
    m=metric_picker.selectbox('Metric',list(METRICS),format_func=METRICS.get,key='pace_metric')
    points = weather_matches.dropna(subset=[m]).assign(
        weather=lambda rows: rows.id.map(lambda run_id: weather_label(conditions.get(run_id))),
        pace_display=lambda rows: rows.pace_min_mi.mul(60).map(pace_label),
        is_race=lambda rows: rows.id.map(lambda run_id: annotations.get(run_id, {}).get('is_race', False)),
        hover_name=lambda rows: [
            escape(name or ('Race' if race else 'Run')) + (' · Race day' if race and name else '')
            for name, race in zip(
                rows.id.map(lambda run_id: annotations.get(run_id, {}).get('name', '')),
                rows.is_race,
            )
        ],
    )
    if points.empty:
        st.info('The matching runs have no data for this metric.')
    else:
        chart_area.caption('Stars mark races. Lines show the five-run median by subtype. Hover for details.')
        zones = [z for z in reversed(zone_names) if points.pace_zone.eq(z).any()]
        selected_zone = zone_picker.segmented_control('Show pace zone', ['All', *zones],
                                             default=max(zones, key=lambda z: points.pace_zone.eq(z).sum()),
                                             key='chart_zone') or 'All'
        palette = px.colors.qualitative.Plotly
        subtype_colors = {
            subtype: palette[i % len(palette)]
            for i, subtype in enumerate(sorted(df.surface.unique()))
        }
        for pace_zone in zones if selected_zone == 'All' else [selected_zone]:
            zone_points = points[points.pace_zone == pace_zone]
            if zone_points.empty:
                continue
            time_chart = go.Figure()
            for subtype, subtype_points in zone_points.groupby('surface', sort=True):
                add_metric_trend(time_chart, subtype_points, m, subtype, subtype_colors[subtype])
            time_chart.update_layout(
                title=f'{pace_zone} · {zone_labels[pace_zone]} min/mi',
                xaxis_title='Run date', yaxis_title=METRICS[m],
                legend_title='Activity subtype', height=320,
            )
            chart_area.plotly_chart(time_chart, key=f'matched_runs_over_time_{pace_zone}', alt=f'{METRICS[m]} trends by activity subtype in {pace_zone}. Stars mark races.')

        matching_summary(weather_matches)
        st.subheader('Matched runs by pace')
        fig = px.scatter(
            points, x='pace_min_mi', y=m, color='pace_zone', symbol='surface',
            category_orders={'pace_zone': list(reversed(zone_names))},
            custom_data=RUN_HOVER_COLUMNS,
            labels={m: METRICS[m], 'pace_min_mi': 'Average pace (min/mi)',
                    'pace_zone': 'Pace zone', 'surface': 'Activity subtype'},
        )
        for trace in fig.data:
            normal_symbol = trace.marker.symbol
            races = [row[-1] for row in trace.customdata]
            trace.update(
                hovertemplate=run_hover_template(m),
                marker=dict(
                    symbol=['star' if race else normal_symbol for race in races],
                    size=[14 if race else 7 for race in races],
                ),
            )
        tick_seconds = list(range(
            int(points.pace_min_mi.min() * 60) // 30 * 30,
            int(points.pace_min_mi.max() * 60) // 30 * 30 + 31, 30,
        ))
        fig.update_xaxes(tickvals=[sec / 60 for sec in tick_seconds],
                         ticktext=[pace_label(sec) for sec in tick_seconds])
        st.plotly_chart(fig, alt=f'{METRICS[m]} by average pace, zone and activity subtype.')
    st.caption('Zones use Garmin whole-run average pace. Use the sidebar filters to narrow the pace range or activity subtypes.')
with compare:
    cut=st.date_input('Form change / comparison date',f.date.iloc[len(f)//2].date(),min_value=lo,max_value=hi)
    rows=[]
    for m,label in METRICS.items():
        a,b,d,n1,n2=matched_comparison(f,m,pd.Timestamp(cut)); rows.append({'Metric':label,'Before median':a,'After median':b,'Delta':d,'Before n':n1,'After n':n2})
    st.dataframe(pd.DataFrame(rows).round(2),hide_index=True,alt='Changes in median mechanics before and after the selected date.')
    st.caption('Compare medians at your selected pace and terrain. Small samples, device changes, fatigue and workout type can confound results. Deltas are not diagnoses or automatic improvement scores.')
with detail:
    labels = {r.id: f"{r.date:%b %d, %Y} · {annotations.get(r.id, {}).get('name') or r.surface} · {r.distance_mi:.2f} mi · {r.date:%H:%M}" for r in f.itertuples()}
    chosen = st.selectbox('Activity', list(labels)[::-1], format_func=labels.get)
    annotation = annotations.get(chosen, {})
    if annotation.get('strava_id'):
        st.link_button('View activity on Strava', 'https://www.strava.com/activities/' + annotation['strava_id'])
    with st.expander('Edit run details, effort and equipment'), st.form(f'run_annotation_{chosen}'):
        name = st.text_input('Run name', value=annotation.get('name', ''), max_chars=120)
        is_race = st.checkbox('Race day', value=annotation.get('is_race', False))
        effort = st.number_input('Perceived effort (1–10)', min_value=1, max_value=10, step=1,
                                 value=annotation.get('effort'), placeholder='Optional · 10 is maximal')
        effort_note = st.text_input('Effort notes', value=annotation.get('effort_note', ''), max_chars=240)
        shoe = st.text_input('Shoe', value=annotation.get('shoe', ''), max_chars=100)
        route = st.text_input('Route label', value=annotation.get('route', ''), max_chars=100)
        if st.form_submit_button('Save run details'):
            try:
                save_run_annotation(DATA, chosen, name, is_race, shoe, route, effort=effort, effort_note=effort_note)
            except OSError as exc:
                st.error(f'Could not save run details ({type(exc).__name__}).')
            else:
                st.rerun()
    _,rec=decode(DATA/(chosen+'.fit'))
    selected_run = df.loc[df.id == chosen].iloc[0]
    report(DATA, selected_run, rec, annotation, (df.date.dt.date == selected_run.date.date()).sum() == 1)
    if rec.empty: st.info('No moving record-level samples.')
    else:
        show_durability(rec)
        m=st.selectbox('Record-level metric',list(METRICS)+['pace_min_mi','elevation_m'],format_func=lambda x: METRICS.get(x,x),key='detail_metric')
        st.plotly_chart(px.line(rec,x='distance_mi' if rec.distance_mi.notna().any() else 'timestamp',y=m,labels={m:METRICS.get(m,m)}), alt=f'{METRICS.get(m,m)} throughout the selected run.')
        st.caption('Record samples may be irregular; missing values and pauses are not interpolated.')
with export:
    st.subheader('Metric availability')
    st.dataframe(pd.DataFrame({'Metric':list(METRICS.values()),'Runs with data':[int(f[m].notna().sum()) for m in METRICS]}),hide_index=True,alt='Matching runs with data for each metric.')
    safe=f.drop(columns=['id']).copy(); safe['date']=safe.date.dt.date
    st.download_button('Download filtered activity CSV',safe.to_csv(index=False),'running_mechanics.csv','text/csv')
    st.dataframe(safe,hide_index=True,alt='Matching activities and metrics included in the export.')
    st.caption('FIT files may contain GPS routes, device identifiers and other private information. CSV omits routes and exact times but still contains personal performance data.')
