import unittest
from tools.transport_lab.clock_lab import Probe, offset_interval, age_interval


class ClockLabTests(unittest.TestCase):
    def setUp(self):
        # Host clock is 1000ns ahead; deliberately asymmetric delay.
        self.p = Probe(1100, 130, 140, 1150)
        self.args = dict(drift_ppm=0, max_age_ns=1000)

    def test_asymmetric_delay(self):
        self.assertEqual(offset_interval([self.p], 140, 1150, **self.args), (970, 1010))
        self.assertEqual(age_interval([self.p], 140, 1150, **self.args), (0, 40))

    def test_intersection(self):
        q = Probe(1200, 205, 206, 1226)
        self.assertEqual(offset_interval([self.p,q], 210, 1230, **self.args), (995,1010))

    def test_drift_widens(self):
        self.assertEqual(offset_interval([self.p], 1140, 2150,
                         drift_ppm=1000, max_age_ns=2000), (968,1011))

    def test_old_probes_rejected(self):
        with self.assertRaisesRegex(ValueError, "no recent"):
            offset_interval([self.p], 140, 2151, **self.args)

    def test_source_age_limit(self):
        with self.assertRaisesRegex(ValueError, "no recent"):
            offset_interval([self.p], 3000, 1150, **self.args)

    def test_host_regression(self):
        with self.assertRaisesRegex(ValueError, "regressed"):
            offset_interval([self.p], 140, 1149, **self.args)

    def test_clock_inconsistency(self):
        q = Probe(1300, 100, 110, 1310)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            offset_interval([self.p,q], 140, 1310, **self.args)

    def test_impossible_probe(self):
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            offset_interval([Probe(100, 100, 200, 101)], 200, 101, **self.args)

    def test_future_only_event(self):
        with self.assertRaisesRegex(ValueError, "future"):
            age_interval([self.p], 200, 1150, **self.args)

    def test_invalid_args(self):
        with self.assertRaises(ValueError):
            offset_interval([self.p], 140, 1150, drift_ppm=-1, max_age_ns=1000)
        with self.assertRaises(ValueError):
            Probe(10, 5, 6, 9)


if __name__ == "__main__":
    unittest.main()
