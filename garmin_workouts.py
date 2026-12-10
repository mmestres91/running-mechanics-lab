"""Shared planned run steps. Distances are metres, times seconds and speeds m/s."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import re

from garmin_fit_sdk import Encoder

from mechanics import MILE
from adaptive import LIBRARY

INTERVALS = {'Marathon effort', 'Steady finish'}
RUNS = INTERVALS | set(LIBRARY) | {'Race'}


@dataclass(frozen=True)
class Step:
    name: str
    intensity: str
    duration: str
    value: float
    target: tuple = ('open', 0, 0)


def pace_seconds(text):
    if not re.fullmatch(r'[0-9]{1,2}:[0-5][0-9]', text.strip()):
        raise ValueError('Enter pace as minutes and seconds per mile, for example 9:30.')
    minutes, seconds = map(int, text.split(':'))
    return minutes * 60 + seconds


def target_range(kind, low, high):
    if kind == 'Pace':
        fast, slow = pace_seconds(low), pace_seconds(high)
        if not 120 <= fast < slow <= 3600:
            raise ValueError('Enter the faster pace first and the slower pace second, between 2:00 and 60:00 per mile.')
        return ('speed', MILE / slow, MILE / fast)
    if kind == 'Heart rate':
        if not (low and high and 1 <= low < high <= 255):
            raise ValueError('Enter a lower and higher heart rate in bpm.')
        return ('heart_rate', low, high)
    return ('open', 0, 0)


def build_steps(session, miles, target, race_km=None, warmup=1.0, cooldown=1.0):
    if session not in RUNS or not 0 < miles <= 1000:
        raise ValueError('Choose an upcoming running workout.')
    # Distance fractions keep every new session within its calendar allocation.
    patterns = {'Threshold reps': (3, .48), 'Short intervals': (5, .30),
                'Marathon blocks': (2, .55), 'Hill repeats': (4, .10),
                'Strides': (4, .04), 'Progression': (1, .35),
                'Fast finish': (1, .22), 'Benchmark': (1, .50)}
    if session in patterns:
        count, fraction = patterns[session]
        total = miles * MILE
        work = total * fraction / count
        if session in ('Strides', 'Hill repeats'):
            work = min(work, 80 if session == 'Strides' else 180)
        jog = work if session == 'Hill repeats' else min(total * .2 / max(1, count-1), 400)
        easy = total - count * work - (count-1) * jog
        warm = easy * (.85 if count == 1 else .55)
        steps = [Step('Easy start', 'warmup', 'distance', warm)]
        for n in range(count):
            if n:
                steps.append(Step('Easy jog', 'recovery', 'distance', jog))
            steps.append(Step(f'{session} {n+1}', 'active', 'distance', work, target))
        return steps + [Step('Cool down', 'cooldown', 'distance', easy-warm)]
    if session in INTERVALS:
        if min(warmup, cooldown) <= 0 or warmup + cooldown >= miles:
            raise ValueError('Leave room for the timed intervals after warm-up and cool-down.')
        return [Step('Warm up', 'warmup', 'distance', warmup*MILE),
                Step('Effort 1', 'active', 'time', 600, target),
                Step('Easy jog', 'recovery', 'time', 180),
                Step('Effort 2', 'active', 'time', 600, target),
                Step('Cool down', 'cooldown', 'distance', cooldown*MILE)]
    meters = race_km * 1000 if session == 'Race' and race_km else miles * MILE
    return [Step(session, 'active', 'distance', meters, target)]


def workout_name(day, session, miles):
    short = {'Marathon effort': '2x10m', 'Steady finish': '2x10m', 'Long easy': 'Long'}.get(session, session)
    return f'{day:%m%d} {short} {miles:g}'[:15]


def encode_fit(name, steps):
    if not steps:
        raise ValueError('A workout needs at least one step.')
    encoder = Encoder()
    serial = int.from_bytes(sha256(repr((name, steps)).encode()).digest()[:4], 'little') or 1
    encoder.on_mesg(0, dict(type='workout', manufacturer='development', product=1,
                            serial_number=serial, time_created=datetime.now(timezone.utc)))
    encoder.on_mesg(26, dict(sport='running', num_valid_steps=len(steps), wkt_name=name))
    for index, step in enumerate(steps):
        kind, low, high = step.target
        # Raw FIT fields use centimetres, milliseconds, mm/s and 100 + absolute bpm.
        scale = 100 if step.duration == 'distance' else 1000
        msg = dict(message_index=index, wkt_step_name=step.name, intensity=step.intensity,
                   duration_type=step.duration, duration_value=round(step.value * scale),
                   target_type=kind, target_value=0)
        if kind != 'open':
            for suffix, value in [('low', low), ('high', high)]:
                msg['custom_target_value_' + suffix] = round(value * 1000) if kind == 'speed' else int(value + 100)
        encoder.on_mesg(27, msg)
    return bytes(encoder.close())
