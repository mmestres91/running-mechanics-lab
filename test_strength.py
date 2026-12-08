from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

import pandas as pd

from strength import FOCUS, day_label, history, schedule, minutes_text
from strava_sync import import_runs, imported_runs
from mechanics import MILE


class StrengthTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.runs = pd.DataFrame([dict(date=pd.Timestamp('2026-01-01T12:00Z'), id='fit', distance_mi=4)])
        self.lift = dict(id=10, start_date='2026-01-03T02:30:00Z', sport_type='WeightTraining',
                         name='Leg day', elapsed_time=2400, average_heartrate=104)
        self.day = date(2026, 1, 2)

    def sync(self, *pages):
        with patch('strava_sync.requests.Session') as session:
            get = session.return_value.__enter__.return_value.get
            get.side_effect = [Mock(json=Mock(return_value=page)) for page in (*pages, [])]
            result = import_runs(self.folder, self.runs, 'test')
            self.assertGreater(get.call_args.kwargs['params']['before'], pd.Timestamp(self.lift['start_date']).timestamp())
            return result

    def test_backfill_and_repeat(self):
        run = dict(id=12, start_date='2026-01-01T12:00:00Z', type='Run', distance=4*MILE, name='Morning')
        other = dict(self.lift, id=11, sport_type='Workout', name='Workout')
        self.assertEqual(self.sync([run, self.lift], [other, self.lift]), (1, 2))
        self.assertEqual(imported_runs(self.folder)['fit']['name'], 'Morning')
        frame, stamp = history(self.folder)
        self.assertTrue(stamp)
        self.assertEqual(set(frame.Focus), {'Lower body', 'Review'})
        lifts = frame[frame.Focus.isin(FOCUS)]
        self.assertEqual(minutes_text(lifts), '40 min')
        self.assertEqual(lifts.iloc[0]['Avg HR'], 104)
        self.assertEqual(day_label(lifts, self.day, {}), 'Logged · Lower body · 40 min')
        with closing(sqlite3.connect(self.folder / 'strava.sqlite')) as db, db:
            db.execute("UPDATE lifts SET override='Upper body' WHERE id='10'")
        self.sync([dict(self.lift, elapsed_time=2700), other])
        updated, _ = history(self.folder)
        self.assertEqual(len(updated), 2)
        self.assertIn('Upper body · 45 min', day_label(updated[updated.Focus.isin(FOCUS)], self.day, {}))

    def test_plan_and_activity_are_independent(self):
        self.assertIsNone(history(self.folder)[1])
        schedule(self.folder, self.day, 'Full body')
        self.sync([dict(self.lift, elapsed_time=None)])
        frame, _ = history(self.folder)
        self.assertEqual(minutes_text(frame), 'Time unavailable')
        self.assertIn('Plan · Full body / Logged', day_label(frame, self.day, schedule(self.folder)))
        self.assertEqual(schedule(self.folder, self.day, 'No lift'), {})
        self.assertEqual(len(history(self.folder)[0]), 1)

    def test_old_run_database_and_empty_sync(self):
        self.sync([])
        with closing(sqlite3.connect(self.folder / 'strava.sqlite')) as db, db:
            db.execute('DROP TABLE lift_sync')
            db.execute('DROP TABLE lifts')
        self.assertIsNone(history(self.folder)[1])
        self.sync([])
        frame, stamp = history(self.folder)
        self.assertTrue(frame.empty)
        self.assertIsNotNone(stamp)
