"""Training decisions based on local, unfiltered running history."""
import pandas as pd


def matched_efforts(runs, annotations, today, weather=None):
    """Pair each recent run with a distinct earlier effort at similar workload."""
    end = pd.Timestamp(today) + pd.Timedelta(days=1)
    split = end - pd.Timedelta(days=28)
    start = split - pd.Timedelta(days=28)
    races = {key for key, note in annotations.items() if note.get('is_race')}
    valid = runs.loc[
        runs.date.between(start, end, inclusive='left') & ~runs.id.isin(races)
        & runs.distance_mi.gt(0) & runs.duration_min.ge(20) & runs.hr_bpm.gt(0)
        & runs.pace_min_mi.gt(0) & runs.surface.ne('unknown')
    ].copy()
    valid['climb'] = valid.ascent_m / valid.distance_mi
    if weather is not None:
        for i, field in enumerate(['temp', 'humidity', 'wind']):
            valid[field] = valid.id.map({k: v[i] for k, v in weather.items()})
        valid = valid.dropna(subset=['temp', 'humidity', 'wind'])
    earlier = valid[valid.date < split]
    pairs = []
    for run in valid[valid.date >= split].sort_values('date', ascending=False).itertuples():
        pace_gap = (earlier.pace_min_mi - run.pace_min_mi).abs() * 60
        distance_gap = (earlier.distance_mi - run.distance_mi).abs()
        climb_gap = (earlier.climb - run.climb).abs()
        if run.surface in ('treadmill', 'indoor_running'):
            climb_gap = climb_gap.fillna(0)
        match = (earlier.surface == run.surface) & (pace_gap <= 15) & (distance_gap <= 1.1) & (climb_gap <= 3)
        if weather is not None:
            match &= (earlier.temp - run.temp).abs().le(8)
            match &= (earlier.humidity - run.humidity).abs().le(15)
            match &= (earlier.wind - run.wind).abs().le(5)
        if not match.any():
            continue
        score = pace_gap / 15 + distance_gap / 1.1 + climb_gap / 3
        index = score[match].idxmin()
        prior = earlier.loc[index]
        pairs.append({
            'Recent': run.date.date(), 'Earlier': prior.date.date(), 'Subtype': run.surface,
            'Recent mi': round(run.distance_mi, 1), 'Earlier mi': round(prior.distance_mi, 1),
            'Recent pace': run.pace_min_mi, 'Earlier pace': prior.pace_min_mi,
            'Recent bpm': run.hr_bpm, 'Earlier bpm': prior.hr_bpm,
            'Change (bpm)': run.hr_bpm - prior.hr_bpm,
        })
        if weather is not None:
            pairs[-1].update({'Recent °F': round(run.temp), 'Earlier °F': round(prior.temp)})
        earlier = earlier.drop(index)
    return pd.DataFrame(pairs)


def next_run(runs, today, recent, baseline, recovery, feeling, race_ids):
    days = runs.date.dt.normalize()
    today = pd.Timestamp(today)
    logged = runs.loc[days <= today].sort_values('date')
    if feeling == 'Pain or illness':
        return 'Pause training today', 'Skip the workout. Seek medical advice for persistent or worsening symptoms.'
    if logged.empty or (today - logged.date.iloc[-1].normalize()).days > 7:
        return 'Update your training history', 'Sync recent runs before using the weekly comparison to plan a workout.'
    latest = logged.iloc[-1]
    flags = [key for key, value in recovery.items() if value['flag']]
    reasons = []
    if feeling == 'Tired or sore':
        reasons.append('You reported fatigue or soreness.')
    if len(flags) >= 2:
        reasons.append('Several recovery measures shifted outside your usual range.')
    last_two = logged[logged.date >= today - pd.Timedelta(days=1)]
    if last_two.id.isin(race_ids).any():
        reasons.append('You raced in the past two calendar days.')
    if reasons:
        return 'Make recovery the priority', ' '.join(reasons) + ' Take a rest day or keep your next run short and conversational. Leave speed work for when you feel recovered.'
    if baseline.empty:
        return 'Build a consistent baseline', 'Keep your next run familiar and conversational. Log several complete weeks before setting a mileage target.'
    if latest.date.date() == today.date():
        return 'Your run is logged', 'Review how the run felt before planning the next session. Avoid chasing extra miles to fill the weekly range.'
    return 'Run easy and check your effort', 'Choose a familiar route at conversational effort. Compare how it feels with similar runs before adding distance.'
