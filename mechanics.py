"""Local Garmin FIT ingestion and pace-matched mechanics analysis."""
from __future__ import annotations
import hashlib, io, json, math, zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile
import pandas as pd

METRICS = {'cadence_spm':'Cadence (steps/min)', 'step_m':'Stride length (m/step)', 'vo_cm':'Vertical oscillation (cm)', 'vr_pct':'Vertical ratio (%)', 'gct_ms':'Ground contact time (ms)', 'balance_pct':'GCT balance (recorded %)', 'hr_bpm':'Heart rate (bpm)', 'power_w':'Power (W)'}
MILE = 1609.344


def load_run_annotations(directory):
    annotations = {}
    for path in Path(directory).glob('*.annotation.json'):
        run_id = path.name.removesuffix('.annotation.json')
        annotations[run_id] = json.loads(path.read_text(encoding='utf-8'))
    return annotations


def save_run_annotation(directory, run_id, name, is_race, shoe='', route='', *, effort=None, effort_note=''):
    update_annotation(directory, run_id, name=name.strip(), is_race=is_race, shoe=shoe.strip(),
                      route=route.strip(), effort=effort, effort_note=effort_note.strip())


def update_annotation(directory, run_id, **changes):
    effort = changes.get('effort')
    if effort is not None and (type(effort) is not int or not 1 <= effort <= 10):
        raise ValueError('Effort must be a whole number from 1 to 10.')
    directory = Path(directory)
    target = directory / f'{run_id}.annotation.json'
    existing = json.loads(target.read_text(encoding='utf-8')) if target.exists() else {}
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            json.dump({**existing, **changes}, temp)
            temp.close()
            temp_path.replace(target)
        finally:
            temp_path.unlink(missing_ok=True)

def number(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def scale(value, divisor=1):
    n = number(value)
    return n / divisor if n is not None else None

def first(d, *keys):
    return next((d[k] for k in keys if d.get(k) is not None), None)

def dynamics(d, avg=False):
    p = 'avg_' if avg else ''
    # FIT stores running cadence in cycles/min; Garmin Connect displays steps/min.
    c = number(first(d, p+'running_cadence', p+'cadence'))
    f = number(d.get(p+'fractional_cadence')) or 0
    return {'cadence_spm': 2*(c+f) if c is not None else None,
            'step_m': scale(d.get(p+'step_length'),1000),
            'vo_cm': scale(d.get(p+'vertical_oscillation'),10),
            'vr_pct': number(d.get(p+'vertical_ratio')),
            'gct_ms': number(d.get(p+'stance_time')),
            'balance_pct': number(d.get(p+'stance_time_balance')),
            'hr_bpm': number(d.get(p+'heart_rate')),
            'power_w': number(d.get(p+'power'))}

def normalize_session(s):
    distance = number(s.get('total_distance'))
    duration = number(s.get('total_timer_time'))
    pace = duration / (distance/MILE)/60 if duration and distance and distance>0 else None
    return {'date':s.get('start_time') or s.get('timestamp'), 'surface':s.get('sub_sport') or 'unknown',
            'distance_mi':scale(distance,MILE), 'duration_min':scale(duration,60), 'pace_min_mi':pace,
            'ascent_m':number(s.get('total_ascent')), **dynamics(s,True)}

def fit_payloads(raw):
    if raw[:2] != b'PK':
        yield raw
        return
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for member in z.infolist():
            if member.filename.lower().endswith('.fit') and member.file_size <= 50_000_000:
                yield z.read(member)

def store(raw, directory):
    directory=Path(directory); directory.mkdir(parents=True,exist_ok=True)
    paths=[]
    for fit in fit_payloads(raw):
        if fit[8:12] != b'.FIT':
            continue
        target=directory/(hashlib.sha256(fit).hexdigest()+'.fit')
        if not target.exists(): target.write_bytes(fit)
        paths.append(target)
    if not paths: raise ValueError('No FIT activity found in file')
    return paths

def weather_cell(session, records):
    if session.get('sub_sport') in ('treadmill', 'indoor_running', 'indoor_track', 'virtual_activity'):
        return None
    def cell(lat, lon):
        if lat is None or lon is None:
            return None
        latitude, longitude = lat * 180 / 2**31, lon * 180 / 2**31
        if abs(latitude) > 90 or abs(longitude) > 180 or (lat == lon == 0):
            return None
        return round(latitude, 1), round(longitude, 1)

    location = cell(session.get('start_position_lat'), session.get('start_position_long'))
    if location:
        return location
    for record in records:
        location = cell(record.get('position_lat'), record.get('position_long'))
        if location:
            return location
    return None


def route_sample(records):
    """Sample the path by distance for local repeat-route comparisons."""
    points = [(r['distance'], r['position_lat'], r['position_long']) for r in records
              if all(r.get(key) is not None for key in ('distance', 'position_lat', 'position_long'))]
    if len(points) < 20 or points[-1][0] < 1000:
        return None
    step = points[-1][0] / 10
    sample = []
    for distance, lat, lon in points:
        if distance >= len(sample) * step - 1:
            sample.append((lat * 180 / 2**31, lon * 180 / 2**31))
    return sample if len(sample) == 11 else None


def decode(path):
    from garmin_fit_sdk import Decoder, Stream
    decoder=Decoder(Stream.from_file(str(path)))
    messages, errors=decoder.read()
    if errors: raise ValueError('FIT decoder reported errors')
    sessions=messages.get('session_mesgs',[])
    running=[s for s in sessions if s.get('sport')=='running']
    # Avoid incorrectly assigning multisport record data to one running session.
    if len(sessions)!=1 or len(running)!=1: return None, pd.DataFrame()
    row=normalize_session(running[0]); row['id']=Path(path).stem
    zones = (messages.get('zones_target_mesgs') or [{}])[-1]
    row['peak_hr'] = number(running[0].get('max_heart_rate'))
    row['lt_hr'] = number(zones.get('threshold_heart_rate'))
    row['ftp_w'] = number(zones.get('functional_threshold_power'))
    row['garmin_effort'] = scale(running[0].get('workout_rpe'), 10)
    row['elapsed_seconds'] = number(running[0].get('total_elapsed_time'))
    row['weather_cell'] = weather_cell(running[0], messages.get('record_mesgs', []))
    if row['weather_cell'] is not None:
        row['route_sample'] = route_sample(messages.get('record_mesgs', []))
    records=[]
    for r in messages.get('record_mesgs',[]):
        speed=number(first(r,'enhanced_speed','speed'))
        if speed is None or speed <= 0: continue
        records.append({'timestamp':r.get('timestamp'),'distance_mi':scale(r.get('distance'),MILE),
                        'pace_min_mi':MILE/speed/60, 'elevation_m':number(first(r,'enhanced_altitude','altitude')),
                        **dynamics(r)})
    return row,pd.DataFrame(records)

def load(directory, summarize_records=None):
    rows=[]; errors=[]
    for path in sorted(Path(directory).glob('*.fit')):
        try:
            row, records = decode(path)
            if row:
                if summarize_records:
                    row['pace_seconds'] = summarize_records(records)
                if not summarize_records:
                    row.pop('route_sample', None)
                rows.append(row)
        except Exception as e: errors.append(f'{path.name[:12]}: {type(e).__name__}')
    df=pd.DataFrame(rows)
    if not df.empty:
        df['date']=pd.to_datetime(df.date,utc=True,errors='coerce')
        df=df.dropna(subset=['date']).sort_values('date')
        # Same start and duration can occur across re-exported versions of a run.
        df['_coverage']=df[list(METRICS)].notna().sum(axis=1)
        df=df.sort_values('_coverage',ascending=False).drop_duplicates(['date','duration_min']).drop(columns='_coverage').sort_values('date')
    return df,errors

def matched_comparison(df, metric, split):
    """Within pre-selected pace/surface range; compare equal-weight activity medians."""
    prior=df.loc[df.date<split,metric].dropna()
    recent=df.loc[df.date>=split,metric].dropna()
    a=prior.median() if len(prior) else None; b=recent.median() if len(recent) else None
    return a,b,(b-a if a is not None and b is not None else None),len(prior),len(recent)


def weekly_mileage(runs, today):
    """Return logged mileage by Monday-start week and for the last seven days."""
    today = pd.Timestamp(today).normalize()
    week_start = today - pd.Timedelta(days=today.dayofweek)
    days = runs.date.dt.normalize()
    miles = pd.Series(runs.distance_mi.to_numpy(), index=days)
    miles = miles.loc[miles.index <= today].dropna()
    first_week = week_start
    if not miles.empty:
        first_day = miles.index.min()
        first_week = first_day - pd.Timedelta(days=first_day.dayofweek)
    weeks = pd.date_range(first_week, week_start, freq='W-MON', name='Week starting')
    totals = miles.resample('W-SUN').sum()
    totals.index = totals.index - pd.Timedelta(days=6)
    totals = totals.reindex(weeks, fill_value=0).rename('Logged miles')
    last_seven = miles.loc[miles.index >= today - pd.Timedelta(days=6)].sum()
    # The initial import boundary and the current week can both be partial.
    baseline = totals.iloc[1:-1].tail(6)
    latest = miles.index.max()
    if baseline.gt(0).sum() < 4 or pd.isna(latest) or (today - latest).days > 14:
        baseline = baseline.iloc[0:0]
    return totals, last_seven, baseline
