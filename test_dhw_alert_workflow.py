import unittest
from datetime import datetime, timezone, timedelta
from dhw_alert_workflow import validate_group, validate_recipients, AlarmEvent, transition, monitoring_preview
from dhw_monitoring_policy import ApprovedLimits

class AlertWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,6,tzinfo=timezone.utc)
        self.limits=ApprovedLimits(100,115,125,140,20)
        self.settings={"systems":["a","b"],"low":110,"high":130,"delay":10,"recipients":[{"channel":"email","address":"test@example.invalid","language":"es"}]}
    def test_group(self):
        self.assertEqual(validate_group(self.settings,{"a":self.limits,"b":self.limits}),{})
    def test_missing_approval(self):
        self.assertTrue(validate_group(self.settings,{"a":self.limits,"b":None}))
    def test_unassigned(self):
        self.assertTrue(validate_group(self.settings,{"a":self.limits}))
    def test_group_limits(self):
        self.assertIn("b",validate_group(self.settings,{"a":self.limits,"b":ApprovedLimits(100,105,125,140,20)}))
    def test_recipients(self):
        self.assertTrue(validate_recipients([]))
        self.assertTrue(validate_recipients([{"channel":"sms","address":"123","language":"en"}]))
        self.assertTrue(validate_recipients(self.settings["recipients"]*2))
    def test_acknowledgment(self):
        event=AlarmEvent("event","a",self.now)
        ack=transition(event,"acknowledge",self.now,actor="test")
        self.assertEqual(ack.acknowledged_by,"test")
        with self.assertRaises(ValueError):
            transition(ack,"escalate",self.now+timedelta(minutes=30),escalation_minutes=10)
    def test_escalation_and_recovery(self):
        event=AlarmEvent("event","a",self.now)
        with self.assertRaises(ValueError):
            transition(event,"escalate",self.now,escalation_minutes=10)
        escalated=transition(event,"escalate",self.now+timedelta(minutes=10),escalation_minutes=10)
        recovered=transition(escalated,"recover",self.now+timedelta(minutes=20))
        self.assertIsNotNone(recovered.recovered_at)
        with self.assertRaises(ValueError):
            transition(recovered,"acknowledge",self.now+timedelta(minutes=30),actor="test")
    def test_monitoring(self):
        preview=monitoring_preview("a",self.now)
        self.assertEqual(preview["desiredIntervalMinutes"],1)
        self.assertIsNone(preview["confirmedIntervalMinutes"])
        self.assertFalse(preview["commandSent"])
        with self.assertRaises(ValueError):
            monitoring_preview("a",self.now,10,10)

if __name__=="__main__":
    unittest.main()
