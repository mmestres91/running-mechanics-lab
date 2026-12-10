"""Date-specific changes to the generated week. Never mutate the source block."""
from copy import deepcopy
from datetime import date, timedelta

from garmin_workouts import RUNS

EASY = {'Easy', 'Recovery', 'Medium-long'}
KEY = RUNS - EASY - {'Race'}
LEGS = {'Full body', 'Lower body'}


def source_index(block, day):
    return block.get('moves', {}).get(day.isoformat(), day.weekday())


def adjusted_slots(week, block):
    start = week['start']
    original = week['miles']
    slots = {}
    for i in range(7):
        day = start + timedelta(days=i)
        if day.isoformat() == block['race']:
            if i in original:
                slots[i] = original[i]
            break
        src = source_index(block, day)
        if src in original and day.isoformat() not in block.get('away', []) and day.isoformat() not in block.get('skipped', []):
            slots[i] = original[src]
    return slots


def edit(block, action, day, today, completed, other=None):
    """Produce a candidate for preview. Moves are permutations within a Monday week."""
    new = deepcopy(block)
    race = date.fromisoformat(block['race'])
    locks = set(new.get('locks', []))
    away = set(new.get('away', []))
    moves = new.setdefault('moves', {})
    easy = set(new.get('easy_dates', []))
    skipped = set(new.get('skipped', []))
    if action == 'Move or swap':
        if not other or other == day or day-timedelta(days=day.weekday()) != other-timedelta(days=other.weekday()):
            raise ValueError('Choose another day in the same training week.')
        days = [day, other]
    elif action in ('Time off', 'Clear time off'):
        if not other or other < day:
            raise ValueError('Choose an end date on or after the start.')
        days = [day+timedelta(days=i) for i in range((other-day).days+1)]
    else:
        days = [day]
    for d in days:
        key = d.isoformat()
        missed = action=='Move or swap' and d==day and day >= today-timedelta(days=today.weekday())
        if d >= race or d in completed or (d < today and not missed):
            raise ValueError('Race day, completed runs and past dates are protected.')
        if key in locks and action != 'Unlock':
            raise ValueError(f'Unlock {d:%b %d} before changing it.')
        if key in skipped and action == 'Move or swap':
            raise ValueError('Restore the skipped run before moving it.')
        if key in away and action not in ('Time off', 'Clear time off'):
            raise ValueError(f'{d:%b %d} is marked as time off.')
    key = day.isoformat()
    if action == 'Move or swap':
        dest = other.isoformat()
        src, dst = source_index(block, day), source_index(block, other)
        monday = day-timedelta(days=day.weekday())
        active = {i for i in range(7) if (monday+timedelta(days=i)).strftime('%A') in block['days']}
        if src not in active or (day < today and dst in active):
            raise ValueError('Choose a scheduled run and a free destination for a missed run.')
        moves[key], moves[dest] = dst, src
        if (key in easy) != (dest in easy):
            easy.symmetric_difference_update({key,dest})
    elif action == 'Skip':
        skipped.add(key)
    elif action == 'Restore skipped run':
        skipped.discard(key)
    elif action == 'Make easy':
        easy.add(key)
    elif action == 'Restore intensity':
        easy.discard(key)
    elif action == 'Lock':
        locks.add(key)
    elif action == 'Unlock':
        locks.discard(key)
    elif action == 'Time off':
        away.update(d.isoformat() for d in days)
    elif action == 'Clear time off':
        away.difference_update(d.isoformat() for d in days)
    else:
        raise ValueError('Unknown calendar change.')
    for field, values in [('locks',locks),('away',away),('easy_dates',easy),('skipped',skipped)]:
        if values or field in new:
            new[field] = sorted(values)
    if not moves:
        new.pop('moves',None)
    return new


def lifting_days(lifts, plans, today):
    result = {date.fromisoformat(d): f'planned {focus.lower()}' for d,focus in plans.items()
              if focus in LEGS and date.fromisoformat(d) >= today}
    for row in lifts.itertuples():
        if row.Focus in LEGS:
            result[row.Date.date()] = f'logged {row.Focus.lower()}'
    return result


def conflicts(calendar, legs):
    issues = {}
    for day, session in calendar.items():
        if session not in KEY:
            continue
        for offset in (0, -1):
            d = day + timedelta(days=offset)
            if d in legs:
                issues.setdefault(day, []).append(f'{legs[d]} lift on {d:%a %b %d}')
        if calendar.get(day-timedelta(days=1)) in KEY | {'Race'} or calendar.get(day+timedelta(days=1)) in KEY | {'Race'}:
            issues.setdefault(day, []).append('adjacent demanding runs')
    return issues


def suggested_move(calendar, legs, day, block, today):
    """Find a free date or easy swap that resolves a conflict without creating another."""
    monday = day-timedelta(days=day.weekday())
    if day.isoformat() in block.get('locks', []):
        return None
    for d in sorted((monday+timedelta(days=i) for i in range(7)),
                    key=lambda x: (calendar.get(x)!='Rest', abs((x-day).days))):
        if d < today or d.isoformat() in block.get('locks', []) or calendar.get(d) not in EASY | {'Rest'}:
            continue
        if (d.isoformat() < block.get('adaptive_start','')) != (day.isoformat() < block.get('adaptive_start','')):
            continue
        trial = dict(calendar)
        trial[day],trial[d] = trial[d],trial[day]
        if d not in conflicts(trial,legs):
            return d
    return None
