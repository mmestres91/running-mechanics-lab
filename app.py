import os
from datetime import date,timedelta
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from mechanics import METRICS,load,store,decode,matched_comparison
from garmin_sync import sync

st.set_page_config(page_title='Running Mechanics Lab',page_icon='🏃',layout='wide')
st.title('Running Mechanics Lab')
st.caption('Personal running dynamics • Compare like with like • Local-first')
DATA=Path(os.getenv('RUNNING_DATA_DIR','data')); DATA.mkdir(parents=True,exist_ok=True)
with st.sidebar:
    st.header('Data acquisition')
    key=st.text_input('Garmin Personal API key',type='password',help='Used only to authenticate directly with Garmin. Leave blank if GARMIN_API_KEY is set.') or os.getenv('GARMIN_API_KEY','')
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
def cached_load(directory,signature): return load(directory)
signature=tuple((p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in sorted(DATA.glob('*.fit')))
df,errors=cached_load(str(DATA),signature)
if errors:
    with st.expander(f'{len(errors)} unreadable FIT files'): st.write(errors)
if df.empty:
    st.info('No running data yet. Sync with your Garmin Personal API key, or upload an original activity FIT/ZIP from Garmin Connect. No synthetic data is displayed.')
    st.stop()
st.sidebar.header('Analysis filters')
# Convert UTC timestamp to user's local analysis date; retain original timestamp for ordering.
df['date']=df.date.dt.tz_convert('America/New_York').dt.tz_localize(None)
lo,hi=df.date.min().date(),df.date.max().date()
period=st.sidebar.date_input('Activity dates',(lo,hi),min_value=lo,max_value=hi)
if len(period)!=2: st.stop()
surfaces=st.sidebar.multiselect('Garmin activity subtype',sorted(df.surface.unique()),default=sorted(df.surface.unique()))
def pace_seconds(value):
    minutes, separator, seconds = value.strip().partition(':')
    if not separator or not minutes.isdecimal() or len(seconds) != 2 or not seconds.isdecimal():
        raise ValueError('Enter pace as m:ss per mile.')
    total = int(minutes) * 60 + int(seconds)
    if int(seconds) >= 60 or total <= 0:
        raise ValueError('Enter pace as m:ss per mile.')
    return total


def pace_label(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    return f'{minutes}:{seconds:02d}'


default_cutoffs = ('6:08', '6:31', '6:58', '7:45', '9:01')
with st.sidebar.expander('Edit pace zone cutoffs'):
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
    st.sidebar.error(str(exc))
    st.stop()

zone_names = ['Z6', 'Z5', 'Z4', 'Z3', 'Z2', 'Z1']
cutoff_labels = [pace_label(limit) for limit in cutoffs]
zone_ranges = [
    f'< {cutoff_labels[0]}',
    *(f'{fast}–{slow}' for fast, slow in zip(cutoff_labels, cutoff_labels[1:])),
    f'> {cutoff_labels[-1]}',
]
zone_labels = dict(zip(zone_names, zone_ranges))
zone = st.sidebar.selectbox(
    'Average pace zone', ['All zones', *reversed(zone_names)],
    format_func=lambda name: f'{name} · {zone_labels[name]}/mi' if name in zone_labels else name,
)
pace_lo = st.sidebar.text_input('Fastest pace (min/mi)', '5:00' if zone == 'All zones' else '', key=f'fastest_{zone}')
pace_hi = st.sidebar.text_input('Slowest pace (min/mi)', '15:00' if zone == 'All zones' else '', key=f'slowest_{zone}')
try:
    fastest = pace_seconds(pace_lo) if pace_lo.strip() else 0
    slowest = pace_seconds(pace_hi) if pace_hi.strip() else float('inf')
    if fastest > slowest:
        raise ValueError('Fastest pace must be less than or equal to slowest pace.')
except ValueError as exc:
    st.sidebar.error(str(exc))
    st.stop()

max_climb=st.sidebar.number_input('Max ascent per mile (m; 0 = no limit)',min_value=0.0,value=0.0,step=5.0)
pace_secs = df.pace_min_mi * 60
# Shared cutoffs start the slower zone, except the Z2 / Z1 cutoff belongs to Z2.
zone_boundaries = [pace_secs < cutoff for cutoff in cutoffs[:-1]]
zone_boundaries.append(pace_secs <= cutoffs[-1])
df['pace_zone'] = pd.Series(zone_names[-1], index=df.index).where(pace_secs.notna())
for name, in_zone in reversed(list(zip(zone_names, zone_boundaries))):
    df.loc[in_zone, 'pace_zone'] = name
f = df[df.date.dt.date.between(*period) & df.surface.isin(surfaces) & pace_secs.between(fastest, slowest)].copy()
if zone != 'All zones':
    f = f[f.pace_zone == zone]
if max_climb>0: f=f[(f.ascent_m/f.distance_mi)<=max_climb]
if f.empty: st.warning('No runs match filters. Widen the dates, pace or terrain selection.'); st.stop()
cols=st.columns(4); cols[0].metric('Matching runs',len(f)); cols[1].metric('Distance',f'{f.distance_mi.sum():.1f} mi'); cols[2].metric('Median cadence',f'{f.cadence_spm.median():.1f} spm' if f.cadence_spm.notna().any() else '—'); cols[3].metric('Median GCT',f'{f.gct_ms.median():.0f} ms' if f.gct_ms.notna().any() else '—')
trend,pace,compare,detail,export=st.tabs(['Trends','Matched runs','Before / after','Run detail','Export & quality'])
with trend:
    st.caption('Each point is one activity; rolling median uses the last five matching runs. Missing fields are not treated as zero.')
    selected=st.multiselect('Mechanics metrics',list(METRICS),default=list(METRICS)[:5],format_func=METRICS.get)
    for m in selected:
        v=f[['date',m]].dropna().sort_values('date')
        if v.empty: st.caption(f'{METRICS[m]}: not recorded'); continue
        fig=go.Figure(); fig.add_scatter(x=v.date,y=v[m],mode='markers',name='Activity'); fig.add_scatter(x=v.date,y=v[m].rolling(5,min_periods=2).median(),name='5-run median',mode='lines'); fig.update_layout(title=METRICS[m],height=300,margin=dict(t=45,b=10)); st.plotly_chart(fig,use_container_width=True)
with pace:
    m=st.selectbox('Metric',list(METRICS),format_func=METRICS.get,key='pace_metric')
    points = f.dropna(subset=[m]).assign(
        pace_display=lambda rows: rows.pace_min_mi.mul(60).map(pace_label)
    )
    if points.empty:
        st.info('The matching runs have no data for this metric.')
    else:
        fig = px.scatter(
            points, x='pace_min_mi', y=m, color='pace_zone', symbol='surface',
            category_orders={'pace_zone': list(reversed(zone_names))},
            custom_data=['pace_display', 'date', 'surface', 'distance_mi'],
            labels={m: METRICS[m], 'pace_min_mi': 'Average pace (min/mi)',
                    'pace_zone': 'Pace zone', 'surface': 'Activity subtype'},
        )
        fig.update_traces(hovertemplate=(
            '%{customdata[1]|%Y-%m-%d} · %{customdata[2]}<br>'
            '%{customdata[0]}/mi · %{customdata[3]:.2f} mi<br>'
            f'{METRICS[m]}: %{{y:.2f}}'
        ))
        tick_seconds = list(range(
            int(points.pace_min_mi.min() * 60) // 30 * 30,
            int(points.pace_min_mi.max() * 60) // 30 * 30 + 31, 30,
        ))
        fig.update_xaxes(tickvals=[sec / 60 for sec in tick_seconds],
                         ticktext=[pace_label(sec) for sec in tick_seconds])
        st.plotly_chart(fig, use_container_width=True)
    st.caption('Select a pace zone and optionally narrow the range. Use one activity subtype and similar terrain. Zones use Garmin whole-run average pace.')
with compare:
    cut=st.date_input('Form change / comparison date',f.date.iloc[len(f)//2].date(),min_value=lo,max_value=hi)
    rows=[]
    for m,label in METRICS.items():
        a,b,d,n1,n2=matched_comparison(f,m,pd.Timestamp(cut)); rows.append({'Metric':label,'Before median':a,'After median':b,'Delta':d,'Before n':n1,'After n':n2})
    st.dataframe(pd.DataFrame(rows).round(2),hide_index=True,use_container_width=True)
    st.caption('Compare medians at your selected pace and terrain. Small samples, device changes, fatigue and workout type can confound results. Deltas are not diagnoses or automatic improvement scores.')
with detail:
    chosen=st.selectbox('Activity',f.id.tolist()[::-1],format_func=lambda k: f.loc[f.id==k,'date'].iloc[0].strftime('%Y-%m-%d %H:%M')+' • '+f'{f.loc[f.id==k,"distance_mi"].iloc[0]:.2f} mi')
    _,rec=decode(DATA/(chosen+'.fit'))
    if rec.empty: st.info('No moving record-level samples.')
    else:
        m=st.selectbox('Record-level metric',list(METRICS)+['pace_min_mi','elevation_m'],format_func=lambda x: METRICS.get(x,x),key='detail_metric')
        st.plotly_chart(px.line(rec,x='distance_mi' if rec.distance_mi.notna().any() else 'timestamp',y=m,labels={m:METRICS.get(m,m)}),use_container_width=True)
        st.caption('Record samples may be irregular; missing values and pauses are not interpolated.')
with export:
    st.subheader('Metric availability')
    st.dataframe(pd.DataFrame({'Metric':list(METRICS.values()),'Runs with data':[int(f[m].notna().sum()) for m in METRICS]}),hide_index=True)
    safe=f.drop(columns=['id']).copy(); safe['date']=safe.date.dt.date
    st.download_button('Download filtered activity CSV',safe.to_csv(index=False),'running_mechanics.csv','text/csv')
    st.dataframe(safe,use_container_width=True,hide_index=True)
    st.caption('FIT files may contain GPS routes, device identifiers and other private information. CSV omits routes and exact times but still contains personal performance data.')
