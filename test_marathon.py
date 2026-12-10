from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pandas as pd

from execution import save_plan
from marathon import assessment, completed_weeks, evidence, forecast_change, priority, weekly_review
from race_forecast import snapshot


class MarathonTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.today = date(2026, 12, 10)
        self.goal = dict(event='Marathon', day='2027-04-18', seconds=10500)
        self.runs = pd.DataFrame([
            dict(id=str(age), date=pd.Timestamp(self.today-timedelta(days=age)), distance_mi=miles,
                 elapsed_seconds=500*miles, duration_min=50, hr_bpm=145, pace_min_mi=8.33,
                 surface='road', ascent_m=10)
            for age,miles in [(65,4),(31,5),(24,6),(17,7),(10,9),(4,13.1),(0,20),(-1,30)]])

    def test_windows(self):
        weeks = completed_weeks(self.runs,self.today)
        self.assertEqual(weeks[0], date(2026,12,7)-timedelta(weeks=1))
        self.assertLess(weeks[-1]-self.runs.date.min().date(),timedelta(days=8))
        e = evidence(self.runs,{'4':{'is_race':True}},self.goal,self.today,self.directory,lambda _: 6)
        self.assertEqual(e['longest'],20)
        self.assertAlmostEqual(e['volume'],(13.1+9+7+6+5)/4)
        self.assertEqual(e['race_date'],date(2026,12,6))
        self.assertIsNone(e['flags'])
        rows = assessment(e,30,12)
        self.assertEqual(rows[-1]['Assessment'],'Need data')
        self.assertEqual(rows[-2]['Assessment'],'Review drift')

    def test_sparse_data_and_priority(self):
        e = evidence(self.runs.iloc[-2:],{},self.goal,self.today,self.directory,lambda _:None)
        self.assertIsNone(e['volume'])
        self.assertIsNone(e['speed'])
        self.assertIsNone(e['aerobic'])
        self.assertEqual(priority(e,None,None,True,True,100)[0],'Training paused')
        self.assertEqual(priority(e,None,None,False,False,7)[0],'Protect the taper')
        self.assertEqual(priority(e,None,None,False,False,100)[0],'Check training coverage')

    def test_weekly_review(self):
        monday = date(2026,11,30)
        save_plan(self.directory,monday,'Easy',[],'Calendar')
        save_plan(self.directory,monday+timedelta(days=1),'Easy',[],'Calendar')
        lifts = pd.DataFrame({'Date':pd.to_datetime(['2026-12-06','2026-12-07'])})
        w = weekly_review(self.runs,{},lifts,True,self.directory,self.goal,monday)
        self.assertEqual((w['planned'],w['matched'],w['days'],w['lifts']),(2,1,2,1))
        self.assertEqual(w['miles'],22.1)
        self.assertIsNone(w['forecast'])

    def test_forecast_same_goal_only(self):
        monday = date(2026,11,30)
        snapshot(self.directory,self.goal,monday,dict(a=10500,raw=11500))
        next_week=monday+timedelta(days=7)
        snapshot(self.directory,self.goal,next_week,dict(a=10500,raw=11440))
        self.assertEqual(forecast_change(self.directory,self.goal,next_week),-60)
        snapshot(self.directory,self.goal,next_week,dict(a=10800,raw=11440))
        self.assertIsNone(forecast_change(self.directory,self.goal,next_week))
