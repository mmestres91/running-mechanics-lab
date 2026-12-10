"""Preview local training edits before committing them to the active block."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
import streamlit as st

from adjustments import KEY, conflicts, edit, lifting_days, source_index, suggested_move
from garmin_workouts import RUNS
from weather import fetch_forecast, forecast_for


def indexed(weeks, schedules):
    return {w['start']+timedelta(days=i): row for w, frame in zip(weeks,schedules)
            for i,row in enumerate(frame.itertuples())}


def calendar_editor(block, today, weeks, schedules, selected, lifts, plans, render, save):
    rows = indexed(weeks,schedules)
    calendar = {d:r.Session for d,r in rows.items()}
    legs = lifting_days(lifts,plans,today)
    issues = conflicts(calendar,legs)
    race = date.fromisoformat(block['race'])
    week = [d for d in rows if selected <= d < selected+timedelta(days=7) and d<race]
    completed = {d for d,v in calendar.items() if v=='Completed'}
    free = [d for d in week if d>=today and d not in completed]
    if not free:
        return
    suggestions = {}
    for d in free:
        if d in issues:
            dest = suggested_move(calendar, legs, d, block, today)
            message = f"{d:%a} · {calendar[d]} · " + ', '.join(issues[d])
            if dest:
                suggestions[d] = dest
                message += f'. Consider moving to {dest:%A}.'
            else:
                message += '. Consider an easy run or moving the lift.'
            st.warning(message)
    with st.expander('Adjust schedule', icon=':material/edit_calendar:'):
        st.caption('Move or swap within the selected week. Time off can span weeks. Locked dates cannot be edited until unlocked. Changes apply only after saving.')
        action = st.selectbox('Change', ['Move or swap','Make easy','Restore intensity','Skip',
                                         'Restore skipped run','Lock','Unlock','Time off','Clear time off','Reset week'], key='schedule_change')
        def label(day):
            r = rows[day]
            return f'{day:%a, %b %d} · {r.Session}' + (f' · {r.Miles:g} mi' if r.Miles else '')
        locks = set(block.get('locks',[]))
        if action=='Reset week':
            if any(d.isoformat() in locks for d in week) or any(d in completed for d in week):
                st.info('Reset is available for weeks without locked dates or completed runs.')
                return
            candidate = dict(block)
            candidate['moves'] = {d:v for d,v in block.get('moves',{}).items() if date.fromisoformat(d) not in week}
            for field in ('easy_dates','away','skipped'):
                candidate[field] = [d for d in block.get(field,[]) if date.fromisoformat(d) not in week]
        else:
            choices = [d for d in free if (d.isoformat() in locks)==(action=='Unlock')]
            if action in ('Move or swap','Make easy','Skip'):
                choices = [d for d in choices if calendar[d] in RUNS]
            if action=='Restore skipped run':
                choices = [d for d in choices if calendar[d]=='Skipped']
            if action=='Make easy':
                choices = [d for d in choices if calendar[d] in KEY]
            if action=='Restore intensity':
                choices = [d for d in choices if d.isoformat() in block.get('easy_dates',[])]
            if action=='Move or swap':
                choices.sort(key=lambda d:d not in suggestions)
                current = next(w for w in weeks if w['start']==selected)
                choices += [d for d in week if d<today and calendar[d]=='No run logged'
                            and source_index(block,d) in current['miles'] and d.isoformat() not in locks
                            and d.isoformat() not in block.get('away',[]) and d.isoformat() not in block.get('skipped',[])]
            if not choices:
                st.caption('No eligible dates in this week.')
                return
            day = st.selectbox('Date to change',choices,format_func=label)
            other = None
            if action=='Move or swap':
                dests = [d for d in free if d!=day and d.isoformat() not in locks
                         and (calendar[d]=='Rest' or (day>=today and calendar[d] in RUNS))]
                dests.sort(key=lambda d:(d!=suggestions.get(day),calendar[d]!='Rest'))
                if not dests:
                    st.caption('No eligible destination this week.')
                    return
                other = st.selectbox('Move to',dests,format_func=label)
                if day<today:
                    st.caption('Only move this missed run if the activity is genuinely missing. Skipping is fine.')
            elif action in ('Time off','Clear time off'):
                other = st.date_input('Through',day,min_value=day,max_value=race-timedelta(days=1),required=True)
            try:
                candidate = edit(block,action,day,today,completed,other)
            except ValueError as exc:
                st.info(str(exc))
                return
        preview = indexed(weeks,render(candidate))
        changed = [d for d in rows if d>=today and rows[d] != preview[d]]
        if changed:
            st.dataframe([{'Day':d,'Before':f'{calendar[d]} · {rows[d].Miles:g} mi',
                           'After':f'{preview[d].Session} · {preview[d].Miles:g} mi'} for d in changed],
                         hide_index=True,alt='All dates affected by the proposed schedule change.')
            trial = conflicts({d:r.Session for d,r in preview.items()},legs)
            for d in changed:
                if d in trial:
                    st.warning(f"{d:%b %d} · " + ', '.join(trial[d]))
        elif action not in ('Lock','Unlock'):
            st.caption('No scheduled sessions change.')
        if action=='Move or swap' and (preview[other].Session not in RUNS or
                                      (day>=today and calendar[other] in RUNS and preview[day].Session not in RUNS)):
            st.info('No remaining mileage for this move.')
            return
        if action=='Move or swap' and day>=today and preview[other].Session != calendar[day]:
            st.info('The destination uses a different training phase or adaptive setting. Check the revised session above.')
        st.caption('Saving can trigger enabled Garmin sync. Review old dates in Garmin workouts after a change.')
        if st.button('Save schedule change', disabled=candidate==block, key='apply_schedule'):
            save(candidate)
            st.rerun()


def forecast_panel(cell, block, today, rows, save):
    with st.expander('Outdoor forecast and effort targets', icon=':material/partly_cloudy_day:'):
        if not cell:
            st.caption('Import a GPS run to choose a forecast area.')
        else:
            st.caption(f'Open-Meteo · Latest outdoor start rounded to {cell[0]:.1f}, {cell[1]:.1f}. Fetching shares only this area and forecast settings. Times are Eastern.')
            hour = st.selectbox('Usual start hour',range(24),index=7,format_func=lambda h:f'{h:02}:00')
            key = f'forecast_{cell}'
            now = datetime.now(ZoneInfo('America/New_York'))
            if st.button('Fetch 7-day forecast'):
                try:
                    st.session_state[key] = (now,fetch_forecast(cell))
                except (requests.RequestException, ValueError, KeyError, TypeError):
                    st.warning('Forecast unavailable. Existing targets are unchanged.')
            if key in st.session_state:
                fetched, forecasts = st.session_state[key]
                st.caption(f'Updated {fetched:%b %d, %H:%M} Eastern')
                if now-fetched > timedelta(hours=6):
                    st.info('Refresh the forecast before using these suggestions.')
                else:
                    for d,r in rows.items():
                        if not today<=d<today+timedelta(days=7) or r.Session not in RUNS or r.Session=='Race':
                            continue
                        f=forecast_for(forecasts,d,hour)
                        if not f:
                            continue
                        st.write(f"**{d:%a %b %d} · {r.Session}** · {f['temp']:.0f}°F, feels like {f['feels']:.0f}°F · {f['humidity']:.0f}% humidity · {f['wind']:.0f} mph wind")
                        if f['effort']:
                            tip = 'Consider running by effort.'
                            if f['alternate'] is not None:
                                tip += f" Cooler forecast at {f['alternate']:02}:00."
                            st.caption(tip)
                            if d.isoformat() not in block.get('effort_dates',[]) and st.button(f'Use open target on {d:%b %d}',key=f'open_{d}'):
                                save(dict(block,effort_dates=block.get('effort_dates',[])+[d.isoformat()]))
                                st.rerun()
                    st.caption('Suggestions appear at a feels-like temperature of 75°F or wind of 20 mph. These are planning cues. Accepted open targets stay on that date until cleared and replace saved targets in batch sync.')
        for d in block.get('effort_dates',[]):
            if d>=today.isoformat() and st.button(f'Clear weather override · {d}',key=f'clear_{d}'):
                save(dict(block,effort_dates=[x for x in block['effort_dates'] if x!=d]))
                st.rerun()
