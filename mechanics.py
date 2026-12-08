"""Local Garmin FIT ingestion and pace-matched mechanics analysis."""
from __future__ import annotations
import hashlib, io, math, zipfile
from pathlib import Path
import pandas as pd

METRICS = {'cadence_spm':'Cadence (steps/min)', 'step_m':'Stride length (m/step)', 'vo_cm':'Vertical oscillation (cm)', 'vr_pct':'Vertical ratio (%)', 'gct_ms':'Ground contact time (ms)', 'balance_pct':'GCT balance (recorded %)', 'hr_bpm':'Heart rate (bpm)', 'power_w':'Power (W)'}
MILE = 1609.344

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
    records=[]
    for r in messages.get('record_mesgs',[]):
        speed=number(first(r,'enhanced_speed','speed'))
        if speed is None or speed <= 0: continue
        records.append({'timestamp':r.get('timestamp'),'distance_mi':scale(r.get('distance'),MILE),
                        'pace_min_mi':MILE/speed/60, 'elevation_m':number(first(r,'enhanced_altitude','altitude')),
                        **dynamics(r)})
    return row,pd.DataFrame(records)

def load(directory):
    rows=[]; errors=[]
    for path in sorted(Path(directory).glob('*.fit')):
        try:
            row,_=decode(path)
            if row: rows.append(row)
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
