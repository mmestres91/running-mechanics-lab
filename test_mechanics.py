import unittest
import pandas as pd
from mechanics import normalize_session, dynamics, matched_comparison, MILE
class MechanicsTests(unittest.TestCase):
    def test_fit_units(self):
        d=dynamics({'avg_cadence':84,'avg_fractional_cadence':.5,'avg_step_length':1150,'avg_vertical_oscillation':84,'avg_stance_time':250},True)
        self.assertEqual(d['cadence_spm'],169); self.assertEqual(d['step_m'],1.15); self.assertEqual(d['vo_cm'],8.4); self.assertEqual(d['gct_ms'],250); self.assertIsNone(d['vr_pct'])
    def test_pace(self):
        self.assertEqual(normalize_session({'total_distance':MILE*4,'total_timer_time':2160})['pace_min_mi'],9)
    def test_compare(self):
        df=pd.DataFrame({'date':pd.to_datetime(['2026-01-01','2026-01-02','2026-02-01']),'vo_cm':[9,8,7]})
        self.assertEqual(matched_comparison(df,'vo_cm',pd.Timestamp('2026-02-01')),(8.5,7,-1.5,2,1))
if __name__=='__main__': unittest.main()
