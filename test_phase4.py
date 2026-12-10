from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from importlib.util import find_spec

import pandas as pd

from adjustments import conflicts, edit, lifting_days, suggested_move
from execution import prescription
from garmin_publish import Conflict, obsolete, publish, remove_entry, upcoming
from training_plan import week_schedule
from weather import fetch_forecast, forecast_for


class ScheduleTests(TestCase):
    def setUp(self):
        self.mon = date(2026,12,7)
        self.thu = self.mon+timedelta(days=3)
        self.sun = self.mon+timedelta(days=6)
        self.block = dict(days=['Tuesday','Wednesday','Friday','Saturday','Sunday'],race='2027-04-18')
        self.week = dict(start=self.mon,phase='Base',long_index=6,miles={1:5,2:5,4:5,5:5,6:10})
        self.runs = pd.DataFrame({'date':pd.to_datetime(['2026-12-08']),'distance_mi':[5.]})

    def plan(self,block):
        return week_schedule(self.runs,self.thu,dict(day=self.block['race'],event='Marathon'),self.week,False,block=block)

    def test_move_swap_and_skip(self):
        new = edit(self.block,'Move or swap',self.sun,self.thu,set(),self.thu)
        self.assertNotIn('moves',self.block)
        plan = self.plan(new)
        self.assertEqual(plan.Session[3],'Long easy')
        self.assertEqual(plan.Session[6],'Rest')
        self.assertEqual(plan.Miles.sum(),25)
        swap = edit(new,'Move or swap',self.thu,self.thu,set(),self.thu+timedelta(days=1))
        self.assertEqual(self.plan(swap).Session[4],'Long easy')
        skip = edit(swap,'Skip',self.thu,self.thu,set())
        self.assertEqual(self.plan(skip).Miles.sum(),20)
        restored = edit(skip,'Restore skipped run',self.thu,self.thu,set())
        self.assertEqual(self.plan(restored).Miles.sum(),25)

    def test_missed_and_protected(self):
        wed = self.thu-timedelta(days=1)
        new = edit(self.block,'Move or swap',wed,self.thu,set(),self.thu)
        self.assertEqual(self.plan(new).Miles.sum(),30)
        locked = edit(self.block,'Lock',self.sun,self.thu,set())
        with self.assertRaises(ValueError):
            edit(locked,'Skip',self.sun,self.thu,set())
        with self.assertRaises(ValueError):
            edit(new,'Move or swap',wed,self.thu,set(),self.sun)
        with self.assertRaises(ValueError):
            edit(new,'Skip',self.thu,self.thu,{self.thu})
        with self.assertRaises(ValueError):
            edit(new,'Time off',self.thu,self.thu,set(),date(2027,4,18))

    def test_late_sync_suppresses_moved_run(self):
        wed=self.thu-timedelta(days=1)
        new=edit(self.block,'Move or swap',wed,self.thu,set(),self.thu)
        self.runs.loc[1]=[pd.Timestamp(wed),5.]
        self.assertEqual(self.plan(new).Session[3],'Rest')
        self.assertEqual(self.plan(new).Miles.sum(),30)

    def test_time_off_across_weeks(self):
        new = edit(self.block,'Time off',self.sun,self.thu,set(),self.sun+timedelta(days=4))
        self.assertEqual(len(new['away']),5)
        self.assertEqual(self.plan(new).Session[6],'Time off')
        self.assertEqual(self.plan(new).Miles.sum(),15)

    def test_lift_warning_and_move(self):
        lifts = pd.DataFrame({'Date':pd.to_datetime(['2026-12-12','2026-12-10']),'Focus':['Lower body','Core']})
        legs = lifting_days(lifts,{},self.thu)
        calendar = {self.sun:'Long easy',self.thu:'Rest'}
        self.assertIn(self.sun,conflicts(calendar,legs))
        self.assertEqual(suggested_move(calendar,legs,self.sun,self.block,self.thu),self.thu)
        legs = lifting_days(lifts,{self.thu.isoformat():'Full body'},self.thu)
        self.assertIsNone(suggested_move(calendar,legs,self.sun,self.block,self.thu))

    @patch('weather.requests.get')
    def test_forecast_and_alternate(self,get):
        get.return_value.json.return_value = {'hourly':dict(time=['2026-12-10T07:00','2026-12-10T12:00'],
            temperature_2m=[66,80],apparent_temperature=[66,85],relative_humidity_2m=[70,55],wind_speed_10m=[5,8])}
        rows = fetch_forecast((40.123,-74.123))
        self.assertEqual(get.call_args.kwargs['params']['latitude'],40.1)
        self.assertFalse(forecast_for(rows,self.thu,7)['effort'])
        self.assertEqual(forecast_for(rows,self.thu,12)['alternate'],7)
        self.assertIsNone(forecast_for(rows,self.sun,12))


@skipUnless(find_spec('garmin_api'),'optional Garmin client')
class ReconcileTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.day=date(2026,12,11)
        self.runs={self.day:('Easy',5,None)}
        self.api=Mock()
        self.api.devices.return_value=[SimpleNamespace(name='Forerunner 955',product=None,device_id=8)]
        self.api.scheduled.return_value=[]
        self.api.create_raw.return_value.workout_id=123
        publish(self.path,self.api,8,self.batch(),self.runs)
        self.api.get_workout.return_value.description=self.api.create_raw.call_args.args[0]['description']
        self.entry=SimpleNamespace(workout_id=123,schedule_id=99,day=self.day,name='Easy')
        self.api.scheduled.return_value=[self.entry]

    def batch(self,dates=()):
        return upcoming(self.path,8,self.day,self.runs,460,effort_dates=dates)

    def test_open_override_then_restore(self):
        self.assertEqual(self.batch()[0][2][0].target[0],'speed')
        batch=self.batch([self.day])
        self.assertEqual(batch[0][2][0].target[0],'open')
        publish(self.path,self.api,8,batch,self.runs,[self.day])
        self.assertEqual(self.batch()[0][2][0].target[0],'speed')

    def test_removal_only_by_schedule_id(self):
        self.assertFalse(obsolete(self.path,8,[]))
        self.assertIn(self.day,obsolete(self.path,8,[self.day]))
        remove_entry(self.path,self.api,8,self.day,123,[self.day])
        self.api.unschedule.assert_called_once_with(99)
        self.assertFalse(obsolete(self.path,8,[self.day]))
        self.assertIsNone(prescription(self.path,self.day))

    def test_ownership_and_retry(self):
        self.api.get_workout.return_value.description='User workout'
        with self.assertRaises(Conflict):
            remove_entry(self.path,self.api,8,self.day,123,[self.day])
        self.api.unschedule.assert_not_called()
        self.api.get_workout.return_value.description=self.api.create_raw.call_args.args[0]['description']
        self.api.unschedule.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):
            remove_entry(self.path,self.api,8,self.day,123,[self.day])
        self.assertTrue(obsolete(self.path,8,[self.day]))
        self.api.scheduled.return_value=[]
        remove_entry(self.path,self.api,8,self.day,123,[self.day])
        self.api.unschedule.assert_called_once()
