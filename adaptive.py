"""Training ranges are transparent coaching estimates, independent of the goal."""
from datetime import timedelta
from statistics import median

from mechanics import MILE, number
from performance import DISTANCES

# Multipliers on estimated marathon seconds/mile and intended perceived effort.
ZONES = {'Recovery': (1.25, 1.40, '2–3'), 'Easy': (1.14, 1.28, '3–4'),
         'Steady': (1.06, 1.13, '5'), 'Marathon': (.99, 1.03, '6'),
         'Threshold': (.93, .97, '7'), 'Intervals': (.87, .92, '8')}
# session -> zone, purpose
LIBRARY = {
    'Recovery': ('Recovery', 'Keep it very light'),
    'Easy': ('Easy', 'Conversational aerobic running'),
    'Long easy': ('Easy', 'Build endurance and rehearse fueling'),
    'Medium-long': ('Easy', 'Extend aerobic time on feet'),
    'Progression': ('Steady', 'Build from easy to steady, then cool down'),
    'Threshold reps': ('Threshold', '3 controlled repeats with easy jogs'),
    'Short intervals': ('Intervals', '5 quick aerobic repeats with easy jogs'),
    'Hill repeats': (None, '4 uphill efforts at 7/10, jog down gently'),
    'Marathon blocks': ('Marathon', '2 controlled blocks at current marathon effort'),
    'Fast finish': ('Steady', 'Finish the long run steady, then cool down'),
    'Strides': (None, '4 relaxed accelerations at 6/10 on flat ground'),
    'Benchmark': (None, 'Controlled steady segment at 6/10 for comparison'),
}


def fitness(runs, annotations, today):
    races, easy = [], []
    for r in runs.sort_values('date', ascending=False).itertuples():
        age = (today - r.date.date()).days
        miles = number(r.distance_mi)
        if not 0 <= age <= 90 or not miles or miles < 2:
            continue
        note = annotations.get(r.id, {})
        if note.get('is_race'):
            seconds = number(r.elapsed_seconds)
            if seconds and 3 <= miles <= 27 and 180 <= seconds/miles <= 1800:
                races.append((seconds/miles * (42195/MILE/miles)**.06, r.date.date()))
        elif age < 42 and number(r.pace_min_mi) and 4 <= r.pace_min_mi <= 30 and (note.get('effort') or 4) <= 4:
            easy.append(r.pace_min_mi * 60)
    if races:
        return races[0][0], f'Latest tagged race · {races[0][1]} · Riegel exponent 1.06'
    if len(easy) >= 4:
        return median(easy)/1.21, f'Provisional · median of {len(easy)} runs over 6 weeks, ≥2 mi, effort ≤4 or unrated'
    return None, 'Need a tagged race in 90 days or four easy or unrated runs of at least 2 mi in six weeks.'


def bounds(anchor, zone):
    if not anchor or not zone:
        return None
    if isinstance(anchor, dict):
        return anchor["ranges"][zone]
    return tuple(round(anchor * factor) for factor in ZONES[zone][:2])


def suggested(session, anchor):
    zone = LIBRARY.get(session, (None,))[0]
    limits = bounds(anchor, zone)
    if limits and 120 <= limits[0] < limits[1] <= 3600:
        return ('speed', MILE/limits[1], MILE/limits[0])
    return ('open', 0, 0)


def goal_anchor(goal):
    distance = DISTANCES[goal['event']] * 1000/MILE
    return goal['seconds']/distance * (42195/MILE/distance)**.06


def choose(week, index, miles, event, trained):
    phase, long = week['phase'], week['long_index']
    if phase == 'Recovery':
        return 'Recovery'
    if phase in ('Cutback', 'Taper', 'Race week') or not trained:
        return 'Long easy' if index == long else 'Easy'
    # Only one quality day per week, at least two days from either long run.
    candidates = [i for i, mi in week['miles'].items() if mi >= 4 and 2 <= (long-i)%7 <= 5]
    rotation = week['start'].toordinal() // 7
    if phase == 'Base':
        session = ('Strides', 'Progression', 'Hill repeats', 'Benchmark', 'Strides')[rotation % 5]
    else:
        specific = 'Marathon blocks' if event == 'Marathon' else 'Progression'
        session = specific if phase == 'Peak' else (specific, 'Threshold reps', 'Fast finish',
                                                     'Short intervals', specific, 'Benchmark')[rotation % 6]
    if index == long:
        return 'Fast finish' if session == 'Fast finish' and miles >= 8 else 'Long easy'
    if candidates and index == max(candidates, key=lambda i: week['miles'][i]) and miles >= 4 and session != 'Fast finish':
        return session
    return 'Medium-long' if miles >= 7 else 'Easy'


def scheduled_target(session, anchor, day, switch):
    return suggested(session, anchor if switch is None or day >= switch else None)


def personalized(runs, annotations, today, profile):
    """Estimate seconds per mile. Only tagged races contribute race equivalents."""
    lt = number(profile.get('lt_seconds'))
    if not lt or not 180 <= lt <= 1800:
        return None
    history = runs[runs.date.dt.date <= today].sort_values('date')
    def latest(column):
        values = history[column].dropna() if column in history else []
        return number(values.iloc[-1]) if len(values) else None

    peak = number(history.peak_hr.max()) if 'peak_hr' in history else None
    lt_hr, ftp = latest('lt_hr'), latest('ftp_w')
    races, easy, indoor = [], [], []
    for r in history.itertuples():
        age = (today - r.date.date()).days
        miles = number(r.distance_mi)
        if not miles or miles < 2:
            continue
        note = annotations.get(r.id, {})
        if note.get('is_race'):
            seconds = number(r.elapsed_seconds)
            if seconds and 3 <= miles <= 27 and 180 <= seconds/miles <= 1800:
                ratio = 42195 / MILE / miles
                races.append((seconds/miles * ratio**.06, 2**(-age/90) / ratio**.5))
            continue
        effort = number(note.get('effort')) or number(getattr(r, 'garmin_effort', None))
        pace = number(r.pace_min_mi)
        if age >= 42 or not effort or not 1 <= effort <= 4 or not pace or not 4 <= pace <= 30:
            continue
        hr = number(getattr(r, 'hr_bpm', None))
        power = number(getattr(r, 'power_w', None))
        if hr and ((peak and hr > .85*peak) or (lt_hr and hr >= lt_hr)):
            continue
        if ftp and power and power >= ftp:
            continue
        (indoor if getattr(r, 'surface', '') == 'treadmill' else easy).append(pace*60)

    # LT carries one full vote. Older and shorter races carry less weight.
    marathon = (lt/.95 + sum(p*w for p,w in races))/(1 + sum(w for _,w in races))
    marathon = min(lt*1.14, max(lt*1.04, marathon))
    ranges = {zone: bounds(marathon, zone) for zone in ZONES}
    ranges['Threshold'] = (round(lt-5), round(lt+5))
    ranges['Intervals'] = (round(lt*.92), round(lt*.97))
    source = 'outdoor'
    if len(easy) < 4 and profile.get('treadmill_calibrated') and len(indoor) >= 4:
        easy, source = indoor, 'treadmill'
    if len(easy) >= 4:
        center = max(marathon*1.19, median(easy))
        ranges['Easy'] = (round(center*.95), round(center*1.05))
        ranges['Recovery'] = (round(center*1.04), round(center*1.16))
    return dict(ranges=ranges, peak=peak, lt_hr=lt_hr, ftp=ftp, races=len(races),
                easy=len(easy), source=source)
