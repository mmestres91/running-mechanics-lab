import unittest
from datetime import date
import pandas as pd
from goal_outlook import outlook
from training_plan import race_evidence
from mechanics import MILE


class GoalOutlookTest(unittest.TestCase):
    def assess(self, miles, seconds, age=10, longest=17, event='Marathon', target=10800):
        today = date(2026, 12, 8)
        goal = dict(event=event, seconds=target)
        runs = pd.DataFrame([dict(id='a', date=pd.Timestamp(today)-pd.Timedelta(days=age),
                                  distance_mi=miles, elapsed_seconds=seconds)])
        race = race_evidence(runs, {'a'}, goal, today)
        return outlook(goal, race, longest, pd.Series([20., 24.]), today)

    def test_short_race(self):
        result = self.assess(3.15, 1290)
        self.assertTrue(result['limited'])
        self.assertEqual(result['label'], 'Unlikely on current form')
        self.assertGreater(result['slow'], result['estimate'])

    def test_endurance_and_age(self):
        half = 21097.5 / MILE
        self.assertEqual(self.assess(half, 4900)['label'], 'Supported by recent training')
        self.assertIn('limited', self.assess(half, 4900, longest=10)['label'])
        self.assertIn('limited', self.assess(half, 4900, age=100)['label'])
        self.assertIsNone(self.assess(half, 4900, age=181))
        self.assertEqual(self.assess(half, 5230)['label'], 'Stretch goal')

    def test_same_distance_fallback(self):
        result = self.assess(5000/MILE, 1200, event='5K', target=1200)
        self.assertEqual(result['estimate'], 1200)


class RaceForecastTest(unittest.TestCase):
    def setUp(self):
        self.goal = dict(day='2027-03-14', event='Marathon', seconds=10800)
        self.race = pd.Series(dict(date=pd.Timestamp('2026-10-04'), distance_mi=3.15, elapsed_seconds=1260))
        self.result = dict(estimate=12000, slow=13000, label='Unlikely on current form')
        self.prior = pd.Series(dict(elapsed_seconds=15060))

    def project(self, plan, paused=False):
        from race_forecast import forecast
        return forecast(self.goal, self.result, self.race, pd.Series([20.]*6), plan, self.prior, paused)

    def test_forecast_moves_with_completed_and_projected_miles(self):
        plain = self.project([])
        build = self.project([40.]*6)
        self.assertEqual(build['combined'], 30)
        self.assertLess(build['raw'], plain['raw'])
        self.assertEqual(build['a'], 10800)
        self.assertEqual(build['c'], 15300)
        self.assertEqual(build['anchor'], 'last same-distance race')
        self.assertEqual(self.project([40.]*6, True)['raw'], plain['raw'])
        self.assertLess(build['a'], build['b'])
        self.assertLess(build['b'], build['c'])

    def test_weekly_snapshot_replaces_same_week_only(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from race_forecast import snapshot, weekly_changes
        with TemporaryDirectory() as root:
            d = Path(root)
            a, b = self.project([]), self.project([40.]*10)
            self.assertIsNone(snapshot(d, self.goal, date(2026,12,7), a))
            self.assertIsNone(snapshot(d, self.goal, date(2026,12,8), b))
            old = snapshot(d, self.goal, date(2026,12,14), a)
            self.assertEqual(old, ('2026-12-07', b))
            self.assertIn('Blended mi/week', str(weekly_changes(old[1], a)))
            self.assertIsNone(snapshot(d, dict(self.goal, day='2027-05-02'), date(2026,12,14), a))

    def test_no_mileage_or_prior_and_shorter_event(self):
        from race_forecast import forecast
        result = forecast(self.goal, self.result, self.race, pd.Series(dtype=float), [40], None)
        self.assertFalse(result['model'])
        self.assertEqual(result['raw'], self.result['estimate'])
        result = forecast(dict(event='5K', seconds=1200), dict(self.result, estimate=1200, slow=1200),
                          self.race, pd.Series([20.]), [], None)
        self.assertEqual((result['b'], result['c']), (1260, 1320))


class TrainingHalfTest(unittest.TestCase):
    def test_training_versus_race(self):
        from goal_outlook import training_halves
        from race_forecast import marathon_seconds
        today = date(2026, 12, 8)
        runs = pd.DataFrame([
            dict(id=k, date=pd.Timestamp(day), distance_mi=miles, elapsed_seconds=6600)
            for k, day, miles in [('progression', '2026-08-16', 13.12),
                                  ('race', '2026-08-30', 13.1), ('short', '2026-08-02', 12),
                                  ('future', '2027-01-10', 13.1), ('old', '2025-01-01', 13.1)]])
        candidates = training_halves(runs, {'race'}, today)
        self.assertEqual(candidates.id.tolist(), ['progression'])
        self.assertAlmostEqual(marathon_seconds(candidates.iloc[0], 30), 14626, delta=1)

    def test_training_effort_preserves_metadata(self):
        from tempfile import TemporaryDirectory
        from mechanics import update_annotation, load_run_annotations, save_run_annotation
        with TemporaryDirectory() as d:
            update_annotation(d, 'training', effort=6, effort_note='Had more in reserve')
            self.assertNotIn('is_race', load_run_annotations(d)['training'])
            save_run_annotation(d, 'training', 'Progression', False, effort=6, effort_note='Had more in reserve')
            update_annotation(d, 'training', route='River')
            record = load_run_annotations(d)['training']
            self.assertEqual(record['effort'], 6)
            self.assertFalse(record['is_race'])
            with self.assertRaises(ValueError):
                update_annotation(d, 'training', effort=11)
