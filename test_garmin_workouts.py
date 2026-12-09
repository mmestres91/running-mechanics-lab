from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock
from importlib.util import find_spec

from garmin_fit_sdk import Decoder, Stream
import pandas as pd

from garmin_publish import Conflict, payload, publish, upcoming
from garmin_workouts import build_steps, encode_fit, target_range
from workout_view import planned_runs
from mechanics import MILE


class FitTests(TestCase):
    def decode(self, steps):
        data = encode_fit('Run test', steps)
        self.assertTrue(Decoder(Stream.from_byte_array(data)).check_integrity())
        messages, errors = Decoder(Stream.from_byte_array(data)).read()
        self.assertFalse(errors)
        self.assertEqual(messages['file_id_mesgs'][0]['type'], 'workout')
        header = messages['workout_mesgs'][0]
        self.assertEqual(header['sport'], 'running')
        self.assertEqual(header['num_valid_steps'], len(steps))
        return messages['workout_step_mesgs']

    def test_intervals(self):
        steps = build_steps('Marathon effort', 6, target_range('Pace', '8:00', '8:30'))
        rows = self.decode(steps)
        self.assertEqual([r['message_index'] for r in rows], list(range(5)))
        self.assertEqual([r['intensity'] for r in rows], ['warmup','active','recovery','active','cooldown'])
        self.assertEqual([r['duration_time'] for r in rows[1:4]], [600,180,600])
        self.assertEqual(rows[2]['target_type'], 'open')
        self.assertAlmostEqual(rows[1]['custom_target_speed_low'], MILE/510, places=3)
        self.assertAlmostEqual(rows[3]['custom_target_speed_high'], MILE/480, places=3)

    def test_distance_and_hr(self):
        row = self.decode(build_steps('Long easy', 9.5, target_range('Heart rate', 130, 150)))[0]
        self.assertEqual(row['custom_target_value_low'], 230)
        self.assertEqual(row['custom_target_value_high'], 250)
        self.assertAlmostEqual(row['duration_distance'], 9.5*MILE, places=2)
        race = self.decode(build_steps('Race', 26.2, ('open',0,0), 42.195))[0]
        self.assertEqual(race['duration_distance'], 42195)

    def test_exclusions(self):
        with self.assertRaises(ValueError):
            target_range('Pace', '8:60', '9:20')
        with self.assertRaises(ValueError):
            target_range('Heart rate', 160, 120)
        start = date(2026, 1, 1)
        plan = pd.DataFrame(dict(Session=['Easy','Rest','Completed','Paused','Race'], Miles=[4,0,4,0,26.2]))
        runs = planned_runs([start], [plan], start+timedelta(days=1), 'Marathon')
        self.assertEqual(list(runs), [start+timedelta(days=4)])


@skipUnless(find_spec('garmin_api'), 'optional Garmin Connect client')
class DeliveryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.day = date(2026,12,30)
        self.api = Mock()
        self.api.devices.return_value = [SimpleNamespace(device_id=5, name='Forerunner 955 Solar', product=None)]
        self.api.scheduled.return_value = []
        self.api.create_raw.return_value.workout_id = 22
        self.runs = {self.day: ('Easy',5,None), self.day+timedelta(days=7):('Easy',7,None)}

    def send(self):
        batch = upcoming(self.directory,5,self.day,self.runs)
        self.assertEqual(len(batch),1)
        return publish(self.directory,self.api,5,batch,self.runs)

    def test_dto(self):
        steps = build_steps('Steady finish', 6, target_range('Pace','8:00','8:30'))
        items = payload(self.day,'Test',steps)['workoutSegments'][0]['workoutSteps']
        self.assertEqual(len(items),5)
        self.assertEqual(items[1]['endConditionValue'],600)
        self.assertAlmostEqual(items[1]['targetValueOne'], MILE/510)
        self.assertEqual(items[2]['stepType']['stepTypeKey'],'recovery')
        hr = payload(self.day,'HR',build_steps('Easy',4,target_range('Heart rate',130,145)))
        self.assertEqual(hr['workoutSegments'][0]['workoutSteps'][0]['targetValueOne'],130)

    def test_repeat_and_update(self):
        self.send()
        self.api.scheduled.return_value = [SimpleNamespace(workout_id=22,day=self.day,name='1230 Easy 5')]
        self.assertIn('Already scheduled', self.send()[0])
        self.api.get_workout.return_value.description = self.api.create_raw.call_args.args[0]['description']
        self.runs[self.day] = ('Easy',6,None)
        self.send()
        self.api.create_raw.assert_called_once()
        self.api.update.assert_called_once()
        self.api.schedule.assert_called_once_with(22,self.day)
        self.assertEqual(self.api.push_to_device.call_count,2)

    def test_schedule_failure_resumes(self):
        self.api.schedule.side_effect = [TimeoutError(),None]
        with self.assertRaises(TimeoutError):
            self.send()
        self.send()
        self.api.create_raw.assert_called_once()
        self.api.push_to_device.assert_called_once_with(22,device_id=5)

    def test_unknown_create_does_not_duplicate(self):
        self.api.create_raw.side_effect = TimeoutError()
        self.api.list_workouts.return_value = []
        with self.assertRaises(TimeoutError):
            self.send()
        with self.assertRaises(Conflict):
            self.send()
        self.api.create_raw.assert_called_once()

    def test_wrong_device(self):
        self.api.devices.return_value = []
        with self.assertRaises(Conflict):
            self.send()
        self.api.create_raw.assert_not_called()
