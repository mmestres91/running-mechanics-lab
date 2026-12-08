"""Within-run changes, time at pace, and race equivalence calculations."""
import pandas as pd

from mechanics import METRICS, MILE

DISTANCES = {'5K': 5, '10K': 10, 'Half marathon': 21.0975, 'Marathon': 42.195}


def moving_samples(records):
    samples = records.dropna(subset=['timestamp', 'pace_min_mi']).sort_values('timestamp').copy()
    gaps = pd.to_datetime(samples.timestamp, utc=True).diff().dt.total_seconds()
    samples['seconds'] = gaps.where(gaps.between(0.001, 10), 0)
    samples = samples[samples.seconds.gt(0) & samples.pace_min_mi.gt(0)].copy()
    samples['moving'] = samples.seconds.cumsum()
    return samples


def pace_histogram(records):
    if records.empty:
        return {}
    samples = moving_samples(records)
    return samples.groupby((samples.pace_min_mi * 60).round()).seconds.sum().to_dict()


def split_metrics(records):
    samples = moving_samples(records)
    if samples.empty or samples.moving.iloc[-1] < 1800:
        return pd.DataFrame(), None
    samples = samples[samples.moving > 600].copy()
    samples['speed'] = MILE / (60 * samples.pace_min_mi)
    midpoint = (600 + samples.moving.iloc[-1]) / 2
    first, last = samples[samples.moving <= midpoint], samples[samples.moving > midpoint]

    def mean(part, field):
        valid = part[field].gt(0)
        weights = part.seconds[valid]
        if weights.sum() < .8 * part.seconds.sum() or not len(weights):
            return None
        return (part[field][valid] * weights).sum() / weights.sum()

    rows = []
    for key in ['speed', 'hr_bpm', 'cadence_spm', 'step_m', 'gct_ms', 'vo_cm', 'power_w']:
        early, late = mean(first, key), mean(last, key)
        if early and late:
            rows.append({'Metric': METRICS.get(key, 'Speed (m/s)'), 'First half': early,
                         'Second half': late, 'Change (%)': (late / early - 1) * 100})
    heart = [mean(part, 'hr_bpm') for part in (first, last)]
    speed = [mean(part, 'speed') for part in (first, last)]
    drift = None
    if all(heart) and all(speed) and abs(speed[1] / speed[0] - 1) <= .05:
        drift = (heart[1] / heart[0] - 1) * 100
    return pd.DataFrame(rows), drift


def race_estimates(distance_mi, seconds):
    def clock(value):
        minutes, sec = divmod(round(value), 60)
        hours, minute = divmod(minutes, 60)
        return f'{hours}:{minute:02}:{sec:02}'

    result = []
    for race, km in DISTANCES.items():
        ratio = km * 1000 / (MILE * distance_mi)
        bounds = sorted(seconds * ratio**exponent for exponent in (1.04, 1.10))
        result.append({'Event': race, 'Estimate': clock(seconds * ratio**1.06),
                       'Model range': f'{clock(bounds[0])} – {clock(bounds[1])}'})
    return pd.DataFrame(result)


def repeat_routes(runs):
    from math import cos, radians, hypot
    groups = []
    for run in runs.sort_values('date').itertuples():
        if not isinstance(run.route_sample, list):
            continue
        for miles, reference, members in groups:
            if abs(miles - run.distance_mi) > max(.1, miles * .03):
                continue
            gaps = [111000 * hypot(a - x, (b - y) * cos(radians(a)))
                    for (a, b), (x, y) in zip(reference, run.route_sample)]
            if max(gaps) <= 200 and sum(gaps) / len(gaps) <= 100:
                members.append(run.id)
                break
        else:
            groups.append((run.distance_mi, run.route_sample, [run.id]))
    return {key: f'Route {i} · {miles:.1f} mi' for i, (miles, _, members) in enumerate(groups, 1)
            if len(members) > 1 for key in members}
