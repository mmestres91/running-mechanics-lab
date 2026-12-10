"""Optional local Garmin Connect delivery. No password or token passes through Streamlit."""
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import streamlit as st

from connections import sync_lock
from garmin_workouts import build_steps, workout_name, INTERVALS
from mechanics import MILE
from adaptive import scheduled_target
from execution import save_plan, clear_plan


class Conflict(Exception):
    pass


def payload(day, name, steps):
    from garmin_api.models.workouts import EnduranceWorkoutSpec
    from garmin_api.services.workouts import build_endurance

    def pace(speed):
        minutes, seconds = divmod(round(MILE / speed), 60)
        return f'{minutes}:{seconds:02d}'

    items = []
    for step in steps:
        kind, low, high = step.target
        item = dict(kind='interval' if step.intensity == 'active' else step.intensity, note=step.name)
        item['duration_s' if step.duration == 'time' else 'distance'] = step.value
        if kind == 'speed':
            item['target'] = dict(pace_per_mile=(pace(low), pace(high)))
        if kind == 'heart_rate':
            item['target'] = dict(heart_rate_bpm=(low, high))
        items.append(item)
    return build_endurance(EnduranceWorkoutSpec(
        sport='running', name=name, steps=items, description=f'Running Mechanics Lab | {day.isoformat()}'))


def ledger(directory):
    db = sqlite3.connect(directory / 'garmin_delivery.sqlite')
    db.execute('''CREATE TABLE IF NOT EXISTS sent
        (device INTEGER, day TEXT, workout INTEGER, digest TEXT, pushed INTEGER,
         options TEXT, PRIMARY KEY(device, day))''')
    db.execute('CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, device INTEGER)')
    return db


def obsolete(directory, device, rest_dates):
    """Only consider known dashboard workouts on explicitly non-running dates."""
    with closing(ledger(directory)) as db:
        items = db.execute('SELECT day,workout,options FROM sent WHERE device=? AND workout IS NOT NULL ORDER BY day',
                           (device,)).fetchall()
    return {date.fromisoformat(day): (wid, json.loads(options).get('session','Run'))
            for day,wid,options in items if date.fromisoformat(day) in rest_dates}


def remove_entry(directory, api, device, day, wid, rest_dates):
    with sync_lock(), closing(ledger(directory)) as db:
        if day not in rest_dates or obsolete(directory,device,rest_dates).get(day,(None,))[0]!=wid:
            raise Conflict('The calendar changed. Refresh the preview.')
        if device not in [d.device_id for d in api.devices() if is_955(d)]:
            raise Conflict('Refresh your Forerunner 955 selection.')
        entries = [e for e in api.scheduled(day.year,day.month) if e.day==day and e.workout_id==wid]
        if len(entries)>1:
            raise Conflict('Duplicate schedule entries. Check Garmin Connect before making changes.')
        if entries:
            entry=entries[0]
            if not entry.schedule_id or api.get_workout(wid).description != f'Running Mechanics Lab | {day.isoformat()}':
                raise Conflict('Could not verify ownership of this calendar entry. No changes made.')
            api.unschedule(entry.schedule_id)
        clear_plan(directory, day, include_garmin=True)
        with db:
            db.execute('DELETE FROM sent WHERE device=? AND day=? AND workout=?', (device,day.isoformat(),wid))
        return 'Removed from Garmin calendar' if entries else 'Already absent from Garmin calendar'


def upcoming(directory, device, today, runs, anchor=None, switch=None, effort_dates=()):
    batch = []
    with closing(ledger(directory)) as db:
        for day, (session, miles, km) in sorted(runs.items()):
            if not today <= day < today + timedelta(days=7):
                continue
            row = db.execute('SELECT options FROM sent WHERE device=? AND day=?',
                             (device, day.isoformat())).fetchone()
            options = json.loads(row[0]) if row else {}
            if options.get('session') != session:
                options = {}
            target = tuple(options.get('target', scheduled_target(session, anchor, day, switch)))
            if day in effort_dates:
                target = ('open', 0, 0)
            steps = build_steps(session, miles, target,
                                km, options.get('warm', 1.), options.get('cool', 1.))
            batch.append((day, workout_name(day, session, miles), steps))
    return batch


def publish(directory, api, device, batch, runs, effort_dates=()):
    """Checkpoint creation before scheduling, and scheduling before the device push."""
    results = []
    with sync_lock(), closing(ledger(directory)) as db:
        if device not in [d.device_id for d in api.devices() if is_955(d)]:
            raise Conflict('The selected Forerunner 955 is no longer on this account. Refresh devices.')
        months = {}
        for day, name, steps in batch:
            key = (device, day.isoformat())
            month = (day.year, day.month)
            if month not in months:
                months[month] = api.scheduled(*month)
            entries = [e for e in months[month] if e.day == day]
            dto = payload(day, name, steps)
            digest = sha256(json.dumps(dto, sort_keys=True).encode()).hexdigest()
            old = db.execute('SELECT workout,digest,pushed FROM sent WHERE device=? AND day=?', key).fetchone()
            wid, previous, pushed = old or (None, None, False)
            if any(e.name == name and (not wid or e.workout_id != wid) for e in entries):
                raise Conflict(f'{day} already has a matching name. Check Garmin Connect before retrying.')
            if old and not wid:
                # A timeout may have occurred after Garmin accepted the create request.
                found = [w for w in api.list_workouts(limit=100) if w.description == dto['description']]
                if len(found) != 1:
                    raise Conflict(f'Cannot confirm whether Garmin created the {day} workout. Check the workout library before retrying.')
                wid = found[0].workout_id
            scheduled = bool(wid and any(e.workout_id == wid for e in entries))
            if scheduled and previous == digest and pushed:
                save_plan(directory, day, runs[day][0], steps, 'Garmin')
                results.append(f'{day} · Already scheduled')
                continue
            if not wid:
                with db:
                    db.execute('INSERT INTO sent VALUES (?,?,NULL,NULL,0,?)', (*key, '{}'))
                try:
                    wid = api.create_raw(dto).workout_id
                except Exception as exc:
                    if getattr(exc, 'status', None) in (400, 401, 403, 429):
                        with db:
                            db.execute('DELETE FROM sent WHERE device=? AND day=? AND workout IS NULL', key)
                    raise
                if not wid:
                    raise Conflict('Garmin did not return a workout ID. Check the Garmin workout library.')
            elif previous != digest:
                owned = api.get_workout(wid)
                if owned.description != dto['description']:
                    raise Conflict(f'{day} no longer matches the dashboard entry. No changes made to this workout.')
                api.update(wid, dto)
            options = dict(session=runs[day][0], target=next(s.target for s in steps if s.intensity == 'active'))
            if day in effort_dates:
                prior = json.loads(db.execute('SELECT options FROM sent WHERE device=? AND day=?',key).fetchone()[0])
                if prior.get('session') == options['session'] and 'target' in prior:
                    options['target'] = prior['target']
                else:
                    options.pop('target', None)
            if options['session'] in INTERVALS:
                options.update(warm=steps[0].value/MILE, cool=steps[-1].value/MILE)
            with db:
                db.execute('INSERT OR REPLACE INTO sent VALUES (?,?,?,?,0,?)',
                           (*key, wid, digest, json.dumps(options)))
            if not scheduled:
                api.schedule(wid, day)
            api.push_to_device(wid, device_id=device)
            with db:
                db.execute('UPDATE sent SET pushed=1 WHERE device=? AND day=?', key)
            save_plan(directory, day, runs[day][0], steps, 'Garmin')
            results.append(f'{day} · Scheduled and queued for watch sync')
    return results


def is_955(device):
    return '955' in f'{device.name} {device.product}'


def delivery_panel(directory, today, runs, selected, anchor=None, switch=None, effort_dates=(), rest_dates=()):
    with st.expander('Send to Garmin Connect'):
        st.caption('Optional unofficial Garmin Connect client. It uses private endpoints that may change. Your Personal API key stays separate.')
        try:
            from garmin_api import auth
            from garmin_api.services import workouts
        except ImportError:
            st.info('Install the optional Garmin client in the dashboard environment.')
            st.code('.venv/bin/python -m pip install -r requirements-garmin.txt')
            return
        if not auth.has_tokens():
            st.write('Sign in once in Terminal on this Mac, then return here. The client stores login tokens under ~/.garmin-api/default unless GARMINTOKENS is set.')
            st.caption('Double-click Connect Garmin.command in the project folder, or run the following command. Keep passwords and verification codes in Terminal.')
            import shlex
            st.code(f'cd {shlex.quote(str(Path(__file__).resolve().parent))} && .venv/bin/garmin login', language='bash')
            if st.button('Check Garmin login'):
                st.warning('No saved Garmin Connect login found. Complete the Terminal login first.')
            return
        try:
            with closing(ledger(directory)) as db:
                enabled = db.execute('SELECT device FROM settings WHERE id=1').fetchone()
            if enabled and st.button('Turn off automatic workout sync'):
                with closing(ledger(directory)) as db, db:
                    db.execute('DELETE FROM settings WHERE id=1')
                st.rerun()
            if st.button('Find my Forerunner 955'):
                st.session_state.watch_choices = {d.device_id: d.name or d.product for d in workouts.devices() if is_955(d)}
            choices = st.session_state.get('watch_choices', {})
            if 'watch_choices' in st.session_state and not choices:
                st.warning('No Forerunner 955 found. Check the connected Garmin account.')
                return
            if not choices and not enabled:
                return
            device = enabled[0] if enabled else st.selectbox('Watch', list(choices), format_func=choices.get)
            batch = upcoming(directory, device, today, runs, anchor, switch, effort_dates)
            st.caption('Single send uses the preview. Batch sync retains targets for the same date and session type unless an effort override is active. Recheck custom targets after moving a workout.')
            stale = obsolete(directory, device, rest_dates)
            if stale:
                st.warning('Previously sent dates are now rest days. Sync replacement workouts first. Removing an entry keeps its workout in the Garmin library.')
                day_to_remove = st.selectbox('Review old Garmin date', list(stale),
                    format_func=lambda d: f'{d:%b %d, %Y} · {stale[d][1]}')
                if st.button(f'Remove {day_to_remove:%b %d} from Garmin calendar'):
                    result = remove_entry(directory, workouts, device, day_to_remove, stale[day_to_remove][0], rest_dates)
                    st.session_state.watch_result = [f'{day_to_remove} · {result}']
                    st.rerun()
            from workout_view import format_target
            for day, name, steps in batch:
                target = next(s.target for s in steps if s.intensity=='active')
                st.write(f'{day:%a, %b %d} · {name} · {len(steps)} steps · {format_target(target)}')
            single = selected and st.button('Send selected run to 955')
            week = st.button('Sync next 7 days', disabled=not batch)
            enable = not enabled and st.button('Enable 7-day sync on open and plan changes', disabled=not batch)
            if enable:
                with closing(ledger(directory)) as db, db:
                    db.execute('INSERT OR REPLACE INTO settings VALUES (1,?)', (device,))
                st.rerun()
            signature = (device, today, repr(batch))
            automatic = enabled and batch and st.session_state.get('watch_attempt') != signature
            if single or week or automatic:
                st.session_state.watch_attempt = signature
                with st.spinner('Checking the Garmin calendar and sending runs…'):
                    result = publish(directory, workouts, device, [selected] if single else batch, runs, () if single else effort_dates)
                st.session_state.watch_attempt = (device, today, repr(upcoming(directory, device, today, runs, anchor, switch, effort_dates)))
                st.session_state.watch_result = result
            for message in st.session_state.get('watch_result', []):
                st.caption(message)
            if enabled:
                st.caption('Automatic sync is on. The dashboard checks the next seven days when opened or the plan changes. Sync your watch with Garmin Connect to receive queued workouts.')
        except Conflict as exc:
            st.session_state.pop('watch_result', None)
            st.error(str(exc))
        except Exception as exc:
            st.session_state.pop('watch_result', None)
            message = {401: 'Sign in again using garmin login.', 429: 'Garmin rate limit reached. Wait before retrying.'}
            st.error(message.get(getattr(exc, 'status', None), 'Garmin sync incomplete. Check Garmin Connect before retrying. Completed steps are saved locally.'))
