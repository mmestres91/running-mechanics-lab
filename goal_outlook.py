"""Current race evidence and fallback pacing. No fitted probability model."""
from datetime import date, timedelta
import sqlite3

import pandas as pd
import streamlit as st

from mechanics import MILE, decode
from performance import split_metrics
from race_forecast import marathon_seconds, forecast, previous_race, snapshot, weekly_changes
from performance import DISTANCES
from race_goal import elapsed


def outlook(goal, race, longest, baseline, today):
    """Compare the target with the same Riegel sensitivity range as Race estimates."""
    if race is None:
        return None
    distance = DISTANCES[goal['event']] * 1000 / MILE
    ratio = distance / race.distance_mi
    fast, slow = sorted(race.elapsed_seconds * ratio ** k for k in (1.04, 1.10))
    estimate = round(race.equivalent)
    target = goal['seconds']
    age = (today - race.date.date()).days
    limited = race.distance_mi < distance * .49 or age > 90
    endurance = pd.notna(longest) and longest >= distance * .5 and not baseline.empty
    if target < round(fast):
        label = 'Unlikely on current form'
    elif target < estimate:
        label = 'Stretch goal'
    elif limited or not endurance:
        label = 'Possible · limited evidence'
    else:
        label = 'Supported by recent training'
    return dict(label=label, estimate=estimate, fast=round(fast), slow=round(slow),
                age=age, limited=limited, distance=distance)


@st.cache_data(show_spinner=False, max_entries=16)
def long_run_drift(path, modified):
    return split_metrics(decode(path)[1])[1]


def training_halves(runs, race_ids, today):
    half = DISTANCES['Half marathon'] * 1000 / MILE
    eligible = runs.loc[~runs.id.isin(race_ids) & runs.elapsed_seconds.gt(0)
                        & runs.date.dt.date.between(today - timedelta(days=365), today)
                        & runs.distance_mi.between(half * .99, half * 1.01)]
    return eligible.sort_values('date', ascending=False)


def compare_half(runs, race_ids, today, values, pace_label, annotations):
    halves = training_halves(runs, race_ids, today)
    if halves.empty:
        return
    with st.expander('Compare a training half marathon'):
        options = halves.set_index('id')
        def label(key):
            run = options.loc[key]
            return f'{run.date:%b %d, %Y} · {run.distance_mi:.2f} mi · {elapsed(run.elapsed_seconds)} · {run.surface}'
        selected = st.selectbox('Training run', list(options.index), format_func=label)
        run = options.loc[selected]
        note = annotations.get(selected, {})
        effort = note.get('effort')
        if effort:
            st.badge(f'Training effort · {effort}/10', color='primary')
        if note.get('effort_note'):
            st.text(note['effort_note'])
        equivalent = run.elapsed_seconds * (42195 / MILE / run.distance_mi) ** 1.06
        st.write(f'**{elapsed(run.elapsed_seconds)}** elapsed · {pace_label(run.elapsed_seconds / run.distance_mi)}/mi · '
                 f'Riegel equivalent **{elapsed(equivalent)}**')
        if effort and effort < 10:
            benchmark = values['b'] * (run.distance_mi * MILE / 42195) ** 1.06
            gap = round(benchmark) - round(run.elapsed_seconds)
            if gap > 0:
                st.write(f'You ran **{elapsed(gap)} faster** than the {elapsed(benchmark)} Riegel benchmark '
                         f'for B at this distance, with effort in reserve. That supports the speed needed for B. '
                         'Holding it over a full marathon is still untested by this run.')
            else:
                st.write('You had effort in reserve. This workout alone cannot establish your race pace.')
            st.caption('The calculations below treat the recorded time as a race result for comparison. No time adjustment is inferred from effort.')
        if values['model']:
            alternative = marathon_seconds(run, values['combined'])
            st.write(f"At the same {values['combined']:.1f} mi/week, the marathon model gives "
                     f"**{elapsed(alternative)}** from this workout versus **{elapsed(values['raw'])}** "
                     "from your tagged race, before rounding.")
        st.caption('This comparison assumes race effort. A controlled progression may understate your racing ability. '
                   'The workout stays separate from A, B, C and weekly history. Includes untagged runs within 1% of half-marathon distance in the past year.')


def show_outlook(goal, race, longest, baseline, today, pace_label, directory, runs,
                 race_ids, planned, paused, pairs, lifts, synced, recovery, annotations):
    result = outlook(goal, race, longest, baseline, today)
    with st.container(border=True, gap='xsmall'):
        st.subheader('Race outlook', anchor=False)
        if not result:
            st.write('Likelihood unknown · No tagged race in the past 180 days.')
            st.caption('Mark a recent race in Activities → Run detail to estimate B and C. Your saved A goal is unchanged.')
            return
        prior = previous_race(runs, race_ids, today, result['distance'])
        values = forecast(goal, result, race, baseline, planned, prior, paused)
        target, backup, cautious = values['a'], values['b'], values['c']
        distance = result['distance']
        st.badge(result['label'], color='orange' if target < result['estimate'] else 'blue')
        grid = st.grid(3, min_column_width=145)
        for name, seconds in [('A · Ambitious', target), ('B · Race day', backup), ('C · Conservative', cautious)]:
            card = grid.cell()
            card.metric(name, elapsed(seconds))
            card.caption(f'{pace_label(seconds / distance)}/mi')
        gap = result['estimate'] - target
        comparison = ('right on target' if gap == 0 else
                      f"{elapsed(abs(gap))} {'slower' if gap > 0 else 'faster'} than A")
        st.write(f"Your {race.date:%b %d} race ({race.distance_mi:.2f} mi) projects to "
                 f"**{elapsed(result['estimate'])}**, {comparison}.")
        if result['limited']:
            st.caption('Limited evidence · The reference race is short relative to your goal or more than 90 days old. B and C are provisional.')
        with st.expander('How B and C were calculated'):
            if values['model']:
                st.write(f"**B** assumes {values['combined']:.1f} mi/week across {len(baseline)} completed weeks "
                         f"and {values['planned']} remaining training weeks before taper. "
                         f"At your recent {values['current']:.1f} mi/week, the model estimates {elapsed(values['current_prediction'])}. "
                         f"With the plan, it estimates **{elapsed(values['raw'])}** before rounding.")
            else:
                st.caption('B uses the current race equivalent. The mileage model needs a marathon goal, recent weekly history and a reference race of about 5K to half marathon.')
            if prior is not None:
                st.write(f"**C** considers your {prior.date:%b %d, %Y} finish of **{elapsed(prior.elapsed_seconds)}**. "
                         f"The slowest reference is your {values['anchor']}.")
            else:
                st.caption(f"C uses your {values['anchor']}. No comparable race was tagged in the past two years.")
        try:
            old = snapshot(directory, goal, today, values)
        except sqlite3.Error:
            st.warning('Weekly history could not be saved. Your current forecast is still available.')
        else:
            if old:
                with st.expander(f"Changes since the week of {old[0]}", expanded=False):
                    for line in weekly_changes(old[1], values):
                        st.write(line)
            else:
                st.caption('First weekly forecast saved. Open the dashboard next week to compare targets and see what changed.')
        if goal['event'] == 'Marathon':
            compare_half(runs, race_ids, today, values, pace_label, annotations)
        with st.expander('Training signals behind the assessment'):
            st.write('Use these checks to judge whether the plan is sustainable. They do not add or subtract minutes directly.')
            if len(pairs) >= 3:
                st.write(f"Matched effort · {pairs['Change (bpm)'].median():+.0f} bpm across {len(pairs)} pairs at similar pace. Lower heart rate can suggest improved efficiency.")
            else:
                st.caption('At least three matched runs are needed for a heart-rate trend.')
            recent = runs[runs.date.dt.date.between(today-timedelta(days=41), today)]
            drift = None
            if pd.notna(longest):
                path = directory / (recent.nlargest(1, 'distance_mi').iloc[0].id + '.fit')
                if path.is_file():
                    try:
                        drift = long_run_drift(str(path), path.stat().st_mtime_ns)
                    except (OSError, ValueError, KeyError):
                        pass
            st.write(f'Longest run · {longest:.1f} mi · Second-half heart-rate drift {drift:+.1f}% at similar speed.'
                     if drift is not None else 'Drift unavailable for the longest recent run. Both halves need similar speed and enough heart-rate samples.')
            if synced:
                count = lifts.Date.dt.date.between(today-timedelta(days=6), today).sum()
                st.write(f'Strength · {count} sessions logged in the last seven days.')
            comparable = [item for item in recovery.values() if item['baseline'] is not None]
            st.write(f"Recovery · {sum(bool(x['flag']) for x in comparable)} of {len(comparable)} comparable measures flagged."
                     if comparable else 'Recovery · More Garmin readings needed for comparison.')
        with st.expander('What would make goal A more realistic?', expanded=False):
            event = goal['event']
            check = {'Marathon': 'Half marathon', 'Half marathon': '10K', '10K': '5K', '5K': '5K'}[event]
            factor = (DISTANCES[check] / DISTANCES[event]) ** 1.06
            st.write(f'**{check} benchmark** · {elapsed(target * factor)} for A · {elapsed(backup * factor)} for B · {elapsed(cautious * factor)} for C')
            if gap > 0:
                st.write(f'At your reference race distance, A would take about **{elapsed(target / (distance / race.distance_mi) ** 1.06)}** '
                         f'compared with your recorded {elapsed(race.elapsed_seconds)}.')
            if event == 'Marathon' and pd.notna(longest):
                st.write(f'**Endurance** · Your longest run in six weeks was {longest:.1f} mi. ' +
                         ('Build toward a comfortable half-marathon distance through the scheduled long runs before adding sustained goal pace.'
                          if longest < distance * .5 else
                          'Check that the final miles of your longer runs stay controlled and that you recover before the next hard session.'))
            if not baseline.empty:
                st.caption(f'Your median is {baseline.median():.1f} mi/week over {len(baseline)} completed weeks. Compare logged weeks with Training plan before increasing mileage.')
            decision = date.fromisoformat(goal['day']) - timedelta(days=28 if event == 'Marathon' else 14)
            when = f'Review by {decision:%b %d}' if today < decision else 'Review now'
            st.write(f'**{when}** · Use a recent race and your long-run history. If only B is supported, start at B pace. If B looks too fast, check C against your long runs. Run by effort if no time target is supported.')
        with st.expander('How the estimate works'):
            st.write(f"Riegel projects elapsed time using the recorded distance and an exponent of 1.06. "
                     f"Using 1.04–1.10 gives {elapsed(result['fast'])}–{elapsed(result['slow'])}. "
                     "A faster goal than the entire range is rated unlikely. A goal between its fast end and the central estimate is a stretch. "
                     "Support also requires a result within 90 days at roughly half the target distance or longer, recent mileage history and a long run of at least half the target distance.")
            st.write('B uses the Vickers–Vertosick one-race marathon equation with recorded elapsed time, assuming average course difficulty. We substitute the mean of completed and scheduled weekly mileage, excluding future taper and race weeks. Pausing excludes future weeks. This is a conditional scenario, not a validated forecast of individual training gains.')
            st.write('C uses the slowest of the 1.04–1.10 range, the current-volume estimate and the latest tagged race within 3% of goal distance in two years. B and C round up to five-minute marks for marathons or minute marks otherwise, each strictly slower than the preceding goal. A stays as entered. Its assessment updates with training.')
            st.caption('Weekly comparisons use the last dashboard visit in each Monday-start week. [Model 1 equation, page 3](https://ddracopo.github.io/papers/sgai2017_marathon_prediction.pdf#page=3)')
            st.caption('Short races can overstate marathon fitness. [Vickers & Vertosick, 2016](https://pmc.ncbi.nlm.nih.gov/articles/PMC5000509/)')
