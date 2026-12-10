"""Race preparation, benchmark execution and completed-week reviews."""
from datetime import timedelta

import streamlit as st

from execution import analyze, save_plan
from garmin_workouts import build_steps, encode_fit, workout_name
from goal_outlook import long_run_drift
from marathon import assessment, completed_weeks, evidence, priority, stored_plans, weekly_review, window
from mechanics import MILE, decode
from workout_view import format_target
from phase_view import clock
from race_goal import elapsed


@st.cache_data(show_spinner=False, max_entries=32)
def work_summary(path, modified, steps):
    parts = analyze(decode(path)[1], steps)
    return [(p['pace'],p['hr']) for p in parts if p['step']['intensity']=='active' and p['complete']]


def benchmark_view(plan, runs, directory, today, annotations, hold):
    st.subheader('Benchmark workouts', anchor=False)
    st.caption('Use the same route and similar weather when repeating a session. Training efforts stay separate from race results.')
    if hold:
        st.info('Benchmark previews are paused for recovery or taper. Follow Today for your next session.')
    elif plan and plan['checks']:
        options = plan['checks']
        day = st.selectbox('Upcoming checkpoint', list(options), key='marathon_checkpoint',
                           format_func=lambda d: f'{d:%b %d, %Y} · {options[d][0]} · {options[d][1]:g} mi')
        session, miles, target = options[day]
        steps = build_steps(session,miles,target)
        if session == 'Benchmark':
            st.write(f'Run the middle work segment of **{miles*.5:.2f} mi at 6/10 effort**. Compare pace and heart rate at the same effort next time.')
        else:
            st.write('Compare the first and last block at current marathon effort. Look for consistent pace without a large rise in heart rate.')
        for s in steps:
            length = f'{s.value/MILE:.2f} mi' if s.duration=='distance' else clock(s.value)
            st.caption(f'{s.name} · {length} · {format_target(s.target)}')
        st.download_button('Download checkpoint (.fit)', encode_fit(workout_name(day,session,miles),steps),
                           file_name=f'{day}-checkpoint.fit', mime='application/octet-stream',
                           on_click=save_plan, args=(directory, day, session, steps, 'FIT download'))
        st.caption('This is an existing session. Use Training plan → Garmin workouts to send it to the watch. Downloading saves the prescription locally without scheduling another run.')
    else:
        st.write('No upcoming benchmark or marathon blocks on the current calendar. Check your adaptive start date and available running days in Training plan.')
    history=[]
    for day,session,steps in stored_plans(directory,today-timedelta(days=119),today):
        if session not in ('Benchmark','Marathon blocks','Marathon effort'):
            continue
        matches=window(runs,day,1)
        if len(matches)!=1:
            continue
        run=matches.iloc[0]
        if annotations.get(run.id,{}).get('is_race'):
            continue
        path=directory/(run.id+'.fit')
        try:
            work=work_summary(str(path),path.stat().st_mtime_ns,steps)
        except (OSError, ValueError, KeyError):
            continue
        if not work or len(work)!=sum(s['intensity']=='active' for s in steps):
            continue
        history.append({'Date':day,'Session':session,'Work pace /mi':' · '.join(clock(x) for x,_ in work),
                        'Avg HR per rep':' · '.join(str(round(hr)) if hr else '—' for _,hr in work),
                        'Run effort /10':annotations.get(run.id,{}).get('effort')})
    if history:
        st.dataframe(history,hide_index=True,alt='Estimated work-step pace and heart rate on dates with a single recorded run.')
        st.caption('Date matches only · estimated from moving samples. Verify each workout in Activities → Run detail.')
    else:
        st.caption('Completed checkpoints will appear here when one run matches a saved workout date and covers all work steps.')


def weekly_view(runs,annotations,lifts,synced,directory,goal,today):
    st.subheader('Weekly coaching review', anchor=False)
    weeks=completed_weeks(runs,today)
    if not weeks:
        st.caption('A full Monday–Sunday week after the first import is needed.')
        return
    monday=st.selectbox('Completed week',weeks,key='review_week',
                        format_func=lambda d:f'{d:%b %d} – {d+timedelta(days=6):%b %d, %Y}')
    w=weekly_review(runs,annotations,lifts,synced,directory,goal,monday)
    cols=st.grid(3,min_column_width=135)
    prior=w['prior']
    cols.cell().metric('Logged miles',f"{w['miles']:.1f}",f"{w['miles']-prior['miles']:+.1f} mi" if prior else None,delta_color='off')
    cols.cell().metric('Running days',w['days'])
    cols.cell().metric('Longest run',f"{w['longest']:.1f} mi" if w['longest'] else '—')
    if not w['days']:
        st.info('No runs recorded. Check sync before interpreting this as a rest week.')
    if prior and w['days']:
        change = w['days'] - prior['days']
        consistency = (f'{abs(change)} more running days' if change > 0 else
                       f'{abs(change)} fewer running days' if change < 0 else 'the same number of running days')
        st.write(f"**What changed** · You logged {consistency} compared with the prior week.")
    if w['planned']:
        st.write(f"**Plan coverage** · Runs logged on {w['matched']} of {w['planned']} saved workout dates. Date matches do not verify execution.")
    else:
        st.caption('No saved prescriptions for this week. Mileage comes from recorded activities.')
    if w['lifts'] is not None:
        st.write(f"**Strength** · {w['lifts']} sessions logged alongside {w['runs']} runs.")
    if w['hr'] is not None:
        st.write(f"**Aerobic trend** · {w['hr']:+.1f} bpm at matched effort across the two 28-day windows ending that Sunday.")
    if w['signals']:
        st.write(f"**Recovery** · {w['flags']} of {w['signals']} comparable Garmin measures flagged.")
    else:
        st.caption('Insufficient Garmin readings for a recovery comparison that week.')
    delta=w['forecast']
    if delta is not None:
        change=f"{elapsed(abs(delta))} {'slower' if delta>0 else 'faster'}" if delta else 'unchanged'
        st.write(f'**Race projection** · {change} before rounding compared with the prior week.')
    else:
        st.caption('Forecast comparison needs consecutive saved weeks with the same race goal.')
    if (w['flags'] or 0)>=2:
        focus='Review recovery before the next quality workout.'
    elif not w['days'] or w['matched']<w['planned']:
        focus='Check missing activity dates and leave missed mileage behind.'
    elif w['hr'] is not None and w['hr']>3:
        focus='Compare another easy run on familiar terrain and check whether heart rate stays elevated.'
    elif prior and w['miles']>prior['miles']:
        focus='Check how the higher mileage felt before extending the next long run.'
    else:
        focus='Repeat a familiar easy route and log perceived effort to track changes.'
    st.write('**Takeaway for the following week** · '+focus)


def marathon_view(runs,annotations,goal,today,directory,lifts,synced,plan,pairs,lighter,paused,days_left,checkpoints,reviews):
    def drift(run_id):
        path=directory/(run_id+'.fit')
        try:
            return long_run_drift(str(path),path.stat().st_mtime_ns)
        except (OSError,ValueError,KeyError):
            return None

    if goal.get('event')=='Marathon' and days_left is not None:
        now=evidence(runs,annotations,goal,today,directory,drift,pairs)
        before=evidence(runs,annotations,goal,today-timedelta(days=28),directory,drift)
        weekly, longest = (plan['weekly'],plan['long']) if plan else (None,None)
        lighter = lighter or bool(plan and plan['recovery'])
        title, detail=priority(now,weekly,longest,lighter,paused,days_left)
        with st.container(border=True):
            st.caption(f"{goal['name']} · {elapsed(goal['seconds'])} goal · {days_left} days to go")
            st.subheader(title,anchor=False)
            st.write(detail)
        st.subheader('Marathon readiness',anchor=False)
        st.caption('Positive race gaps mean slower than goal. A dash means more data is needed. These are training indicators, not finish probabilities.')
        rows=assessment(now,weekly,longest)
        for row,old in zip(rows,assessment(before,None,None)):
            row['4 weeks ago']=old['Now']
        st.dataframe(rows,hide_index=True,column_order=['Component','Now','4 weeks ago','Assessment','Reference'],
                     alt='Race speed, training volume, endurance, aerobic trend, durability and recovery compared with four weeks ago.')
        with st.expander('How to read the scorecard'):
            st.write('These indicators describe training evidence. They cannot predict a finish probability. A dash means evidence is missing.')
            st.write('Positive race gaps mean slower than goal using the Race outlook equivalent. Races older than 90 days or shorter than 12.8 mi give limited evidence.')
            st.write('Mileage and longest training run are compared with 90% of this week’s calendar targets. Cutbacks and taper can lower those targets. Never add miles to chase a status.')
            st.write('Matched heart rate needs three pairs. Changes within 3 bpm count as stable. Long-run drift above 5% prompts review at similar speed. Heat, terrain and fatigue can affect both. Recovery counts flagged measures with enough readings.')
        with checkpoints:
            benchmark_view(plan,runs,directory,today,annotations,lighter or paused or days_left<=20)
    else:
        checkpoints.info('Set a future marathon in Goal & splits to see checkpoints.')
        if days_left is None:
            st.info('Set a future race in Goal & splits to see readiness.')
    with reviews:
        weekly_view(runs,annotations,lifts,synced,directory,goal,today)
