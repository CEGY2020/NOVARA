import unittest
from datetime import datetime, timedelta, timezone
from dhw_monitoring_policy import ApprovedLimits, validate_alarm, make_lease, desired_monitoring

class MonitoringPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, tzinfo=timezone.utc)
        # Synthetic limits for tests only, never operating recommendations.
        self.limits = ApprovedLimits(100, 115, 125, 140, 20)

    def test_valid_alarm(self):
        self.assertEqual(validate_alarm(110, 130, 15, self.limits), [])

    def test_invalid_alarm(self):
        for args in [(80,130,15), (110,160,15), (110,130,90),
                     (130,110,15), (float("nan"),130,15), (110,130,True)]:
            self.assertTrue(validate_alarm(*args, self.limits))
        self.assertTrue(validate_alarm(110,130,15,None))

    def test_warning_and_expiry(self):
        lease = make_lease("synthetic-a", self.now)
        self.assertEqual(desired_monitoring(lease,self.now),(1,False))
        self.assertEqual(desired_monitoring(lease,self.now+timedelta(minutes=50)),(1,True))
        self.assertEqual(desired_monitoring(lease,self.now+timedelta(minutes=60)),(15,False))

    def test_resolution_and_independence(self):
        lease = make_lease("synthetic-a", self.now)
        self.assertEqual(desired_monitoring(lease,self.now,resolved=True),(15,False))
        self.assertEqual(desired_monitoring(None,self.now),(15,False))
        reset = make_lease(lease.system_id,self.now+timedelta(minutes=55))
        self.assertEqual(desired_monitoring(reset,self.now+timedelta(minutes=60)),(1,False))

    def test_invalid_lease(self):
        for duration,warning in [(0,1),(60,60),(1441,10),(True,1)]:
            with self.assertRaises(ValueError):
                make_lease("synthetic-a",self.now,duration,warning)

if __name__ == "__main__":
    unittest.main()
