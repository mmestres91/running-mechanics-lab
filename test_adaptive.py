from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pandas as pd
from garmin_fit_sdk import Decoder, Stream

from adaptive import LIBRARY, fitness, suggested, choose, personalized, scheduled_target
from execution import analyze, prescription, review, save_plan
from garmin_workouts import build_steps, encode_fit, Step
from garmin_publish import upcoming
from mechanics import MILE

TODAY = date(2026, 12, 10)


class AdaptiveTests(TestCase):
    def test_fitness(self):
        runs = pd.DataFrame([dict(id=str(i), date=pd.Timestamp(TODAY-timedelta(days=i)),
                                  pace_min_mi=10, distance_mi=5, elapsed_seconds=3000)
                             for i in range(4)])
        self.assertAlmostEqual(fitness(runs, {}, TODAY)[0], 600/1.21)
        self.assertIsNone(fitness(runs, {'0': {'effort': 7}}, TODAY)[0])
        self.assertIn('tagged race', fitness(runs, {'0': {'is_race': True}}, TODAY)[1])
        self.assertIsNone(fitness(runs, {}, TODAY+timedelta(days=91))[0])

    def test_personalized_paces(self):
        runs = pd.DataFrame([dict(id=str(i), date=pd.Timestamp(TODAY-timedelta(days=i)),
                                  pace_min_mi=10, distance_mi=5, elapsed_seconds=3000,
                                  garmin_effort=3, peak_hr=190+i, hr_bpm=155,
                                  power_w=300, ftp_w=380, lt_hr=180)
                             for i in range(7)])
        runs.loc[0, 'hr_bpm'] = 170
        runs.loc[1, 'power_w'] = 390
        notes = {'2': {'effort': 8}}
        model = personalized(runs, notes, TODAY, {'lt_seconds': 420})
        self.assertEqual((model['peak'], model['easy'], model['races']), (196, 4, 0))
        self.assertEqual(model['ranges']['Easy'], (570, 630))
        self.assertEqual(model['ranges']['Threshold'], (415, 425))
        self.assertEqual(suggested('Threshold reps', model), ('speed', MILE/425, MILE/415))
        self.assertEqual(scheduled_target('Threshold reps', model, TODAY, TODAY+timedelta(days=1))[0], 'open')
        self.assertIsNone(personalized(runs, notes, TODAY, {}))
        runs['surface'] = 'treadmill'
        notes['0'] = {'is_race': True}
        indoor = personalized(runs, notes, TODAY, {'lt_seconds': 420, 'treadmill_calibrated': True})
        self.assertEqual((indoor['source'], indoor['easy'], indoor['races']), ('treadmill', 4, 1))
        self.assertGreater(indoor['ranges']['Marathon'][0], model['ranges']['Marathon'][0])

    def test_library_roundtrip(self):
        for session in LIBRARY:
            with self.subTest(session=session):
                steps = build_steps(session, 6, suggested(session, 460))
                self.assertAlmostEqual(sum(s.value for s in steps), 6*MILE)
                self.assertTrue(all(s.value>0 for s in steps))
                messages, errors = Decoder(Stream.from_byte_array(encode_fit('check',steps))).read()
                self.assertFalse(errors)
                self.assertEqual(len(messages['workout_step_mesgs']),len(steps))

    def test_phase_and_spacing(self):
        for phase in ['Base','Specific','Peak','Taper','Cutback','Recovery']:
            for i in range(24):
                w = dict(start=TODAY+timedelta(weeks=i), phase=phase, long_index=6, miles={0:5,2:6,5:6,6:12})
                hard = [d for d,m in w['miles'].items() if choose(w,d,m,'Marathon',True)
                        not in ('Easy','Long easy','Medium-long','Recovery')]
                self.assertLessEqual(len(hard), 1)
                self.assertNotIn(5, hard)
                self.assertNotIn(0, hard)
                if phase in ('Recovery','Taper','Cutback'):
                    self.assertFalse(hard)

    def test_prescription_priority_and_batch(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            runs = {TODAY: ('Threshold reps', 5, None)}
            steps = upcoming(path, 1, TODAY, runs, 450)[0][2]
            self.assertEqual(steps[1].target, suggested('Threshold reps',450))
            save_plan(path,TODAY,'Threshold reps',steps,'Garmin')
            save_plan(path,TODAY,'Easy',[],'Calendar')
            session, saved, source = prescription(path,TODAY)
            self.assertEqual((session,source),('Threshold reps','Garmin'))
            self.assertEqual(len(saved),len(steps))

    def test_steps_and_incomplete(self):
        rec = pd.DataFrame(dict(timestamp=pd.date_range('2026-12-10',periods=101,freq='s'),
                                pace_min_mi=[10.]*101, hr_bpm=[150]*101))
        steps = [asdict(Step('Rep','active','distance',MILE/12,('speed',2,3))),
                 asdict(Step('Rep','active','time',50,('heart_rate',140,155)))]
        self.assertEqual(review(analyze(rec,steps),steps)[:3],(2,2,1.0))
        self.assertEqual(review(analyze(rec.iloc[:71],steps),steps)[0],1)
        rec['hr_bpm'] = None
        self.assertEqual(analyze(rec,steps)[1]['coverage'],0)
        self.assertEqual(analyze(pd.DataFrame(),steps),[])

    def test_effort_signal_only_for_unique_easy_runs(self):
        from execution import effort_warning
        r = pd.DataFrame([dict(id='a',date=pd.Timestamp(TODAY))])
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            save_plan(path,TODAY,'Easy',[],'Calendar')
            self.assertTrue(effort_warning(r,{'a':{'effort':8}},path,TODAY))
            self.assertIsNone(effort_warning(r,{'a':{'effort':4}},path,TODAY))
            self.assertIsNone(effort_warning(pd.concat([r,r]),{'a':{'effort':8}},path,TODAY))
            self.assertIsNone(effort_warning(r,{'a':{'effort':8}},path,TODAY+timedelta(days=3)))

    def test_scheduled_start_and_legacy_blocks(self):
        from training_plan import adaptive_start
        block = dict(start='2026-12-07')
        self.assertIsNone(adaptive_start(block))
        block.update(adaptive=True)
        self.assertEqual(adaptive_start(block),date(2026,12,7))
        block.update(adaptive_start='2027-01-04')
        self.assertEqual(adaptive_start(block),date(2027,1,4))
        block.update(adaptive=False)
        self.assertIsNone(adaptive_start(block))

    def test_mixed_week_and_garmin_boundary(self):
        from training_plan import week_schedule
        monday = date(2027,1,4)
        switch = monday + timedelta(days=2)
        runs = pd.DataFrame(dict(date=pd.to_datetime([]),distance_mi=[]))
        week = dict(start=monday, phase='Peak', long_index=6, miles={0:5,2:6,6:10})
        goal = dict(day='2027-04-18', event='Marathon')
        plan = week_schedule(runs,monday,goal,week,False,switch,450)
        self.assertEqual(plan.Session[0],'Marathon effort')
        self.assertEqual(plan.Session[2],'Easy')
        self.assertIn('/mi',plan.Focus[2])
        self.assertEqual(plan.Miles.sum(),21)
        with TemporaryDirectory() as tmp:
            batch = upcoming(Path(tmp),1,monday,{d:('Easy',5,None) for d in (monday,switch)},450,switch)
            self.assertEqual([steps[0].target[0] for _,_,steps in batch],['open','speed'])
        week['phase']='Base'
        mixed = week_schedule(runs,monday,goal,week,False,switch,450)
        self.assertNotIn('/mi',mixed.Focus[0])
        self.assertNotEqual(mixed.Session[2],'Easy')
        self.assertEqual(week_schedule(runs,monday,goal,week,True,switch,450).Session[2],'Paused')
