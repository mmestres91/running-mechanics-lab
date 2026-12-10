"""Phase 3 training and activity panels."""
import pandas as pd
import streamlit as st

from mechanics import MILE
from performance import moving_samples
from adaptive import LIBRARY, ZONES, bounds, goal_anchor
from execution import analyze, prescription, review
from weather import cached_weather, weather_label
from workout_view import format_target


def clock(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    return f'{minutes}:{seconds:02d}'


def band(anchor, zone):
    limits = bounds(anchor, zone)
    return '–'.join(map(clock, limits)) if limits else '—'


def paces(standard, reason, goal, previous, estimate=None, profile=None):
    with st.container(border=True):
        st.subheader('Your training paces', anchor=False)
        target = goal_anchor(goal) if goal else None
        active = estimate and profile.get('enabled')
        if estimate:
            st.write('**Personalized paces active**' if active else '**Standard paces active** · Personalized ranges are a preview.')
            st.caption(f"Garmin threshold {clock(profile['lt_seconds'])}/mi · {estimate['races']} tagged races · "
                       f"{estimate['easy']} qualifying {estimate['source']} runs in six weeks")
        rows = []
        for zone, (_, _, effort) in ZONES.items():
            row = {'Zone': zone, 'Standard /mi': band(standard, zone)}
            if estimate:
                row['Personalized /mi'] = band(estimate, zone)
            row.update({'Standard 4w ago /mi': band(previous, zone),
                        'Goal equivalent /mi': band(target, zone), 'Effort /10': effort})
            rows.append(row)
        st.dataframe(rows, hide_index=True, alt='Training pace ranges, goal equivalents and perceived effort.')
        st.caption(f'Standard model · {reason}. Historical estimates use today’s activity labels. Use effort on hills and in heat.')
        if estimate:
            with st.expander('Your profile and how paces are calculated'):
                peak, hr, ftp = estimate['peak'], estimate['lt_hr'], estimate['ftp']
                if peak:
                    st.write(f'Highest recorded running HR **{peak:.0f} bpm**' +
                             (f' · Threshold HR **{hr:.0f} bpm** ({hr/peak:.0%} of peak)' if hr else ''))
                if ftp and profile.get('weight_lb'):
                    st.write(f"Threshold power **{ftp:.0f} W** · {ftp/(profile['weight_lb']*.45359237):.2f} W/kg")
                if profile.get('strap'):
                    st.caption(f"{profile['strap']} · Age {profile['age']} · {profile['height_in']} in · "
                               f"{profile['weight_lb']} lb · Garmin VO₂ max {profile['vo2max']} (estimate only)")
                st.write('Threshold uses your reported Garmin pace ±5 seconds per mile. Interval times use 92–97% of threshold seconds per mile.')
                st.write('Marathon effort blends threshold pace divided by 0.95 with tagged race equivalents (Riegel 1.06). Race weight halves every 90 days and favors longer races. The estimate stays 4–14% slower than threshold. Training efforts stay out of the race calculation.')
                st.write('Easy runs must be at least two miles with effort 1–4/10. Your rating overrides Garmin. We exclude runs above 85% of observed peak HR or at or above threshold HR or power when available. Calibrated treadmill runs form a separate fallback group.')
                st.write('With four qualifying runs, the easy range spans ±5% of median pace, with its center at least 19% slower than marathon pace. Recovery adds 4–16% to that center. With fewer runs, both ranges use marathon pace multipliers. These are coaching estimates.')
        with st.expander('How workouts are selected'):
            st.write('Base weeks rotate short skills and controlled efforts. Specific weeks add longer blocks or repeats. Each build week allows one quality day, separated from long runs. Recovery and taper weeks stay easy.')
            st.dataframe([{'Workout': name, 'Target': zone or 'By effort', 'Purpose': purpose}
                          for name,(zone,purpose) in LIBRARY.items()], hide_index=True,
                         alt='Training purpose and effort guidance for each available workout.')


def report(directory, run, records, note, unique):
    day = run.date.date()
    saved = prescription(directory, day)
    with st.container(border=True):
        st.subheader('Post-run coaching', anchor=False)
        conditions = weather_label(cached_weather(directory).get(run.id)).removesuffix('<br>') or 'Weather unavailable'
        st.caption(f'{day:%b %d, %Y} · {run.distance_mi:.2f} mi · {conditions} · '
                   + (f'{run.ascent_m:.0f} m climb' if pd.notna(run.ascent_m) else 'Climb unavailable'))
        if not saved or not unique:
            st.write('Multiple runs on this date. Select the run that followed the plan.' if saved else
                     'No saved workout for this date. Only recorded performance is shown.')
            if not saved or not st.checkbox('Compare this activity with the planned workout', key='match_'+run.id):
                if pd.notna(run.pace_min_mi):
                    st.write(f'Average pace **{clock(run.pace_min_mi*60)}/mi** · Reported effort **{note.get("effort") or "—"}/10**')
                if not records.empty:
                    samples = moving_samples(records)
                    if not samples.empty and samples.moving.iloc[-1] >= 600:
                        midpoint = samples.moving.iloc[-1] / 2
                        def average(segment):
                            return 60 * segment.seconds.sum() / (segment.seconds / segment.pace_min_mi).sum()
                        change = average(samples[samples.moving > midpoint]) - average(samples[samples.moving <= midpoint])
                        direction = 'slower' if change > 0 else 'faster'
                        st.caption(f'Second half · {abs(change):.0f} s/mi {direction} by moving time. Compare similar routes and session types before drawing conclusions.')
                return
        session, steps, source = saved
        st.write(f'**{session}** · {source} · matched by date')
        st.caption('Estimated from moving time and FIT distance or speed, starting at the first moving sample. Manual laps, pauses and route changes can shift boundaries.')
        if unique and not st.checkbox('This run followed the saved workout', value=True, key='confirm_'+run.id):
            return
        rows = analyze(records, steps)
        if not rows:
            st.info('No usable moving samples for a step comparison.')
            return
        done, total, accuracy, fade, advice = review(rows, steps)
        grid = st.grid(3, min_column_width=140)
        grid.cell().metric('Work steps covered', f'{done}/{total}')
        grid.cell().metric('Time in target', f'{accuracy:.0%}' if accuracy is not None else '—')
        grid.cell().metric('Last vs first rep', f'{fade:+.0f} s/mi' if fade is not None else '—')
        st.write(advice)
        st.caption('Time in target uses measured work seconds only. A covered step reached at least 98% of its planned duration or distance. A positive pace change means the last repeat was slower.')
        zone = LIBRARY.get(session, (None,))[0]
        if zone:
            st.caption(f'Work effort · expected {ZONES[zone][2]}/10 · reported for the run {note.get("effort") or "—"}/10')
        table = []
        for i,s in enumerate(steps):
            row = rows[i] if i < len(rows) else None
            table.append({'Step': s['name'], 'Plan': clock(s['value']) if s['duration']=='time' else f"{s['value']/MILE:.2f} mi",
                          'Target': format_target(s['target']),
                          'Actual': (clock(row['seconds']) if s['duration']=='time' else f"{row['miles']:.2f} mi") if row else '—',
                          'Pace /mi': clock(row['pace']) if row else '—',
                          'Avg bpm': round(row['hr']) if row and row['hr'] else None,
                          'In range': f"{row['inside']/row['coverage']:.0%}" if row and row['coverage'] else '—',
                          'HR drop (bpm)': round(row['drop']) if row and s['intensity']=='recovery' and pd.notna(row['drop']) else None})
        st.dataframe(table, hide_index=True, alt='Planned and estimated completed steps with pace, heart rate and recovery.')
