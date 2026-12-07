import unittest
from unittest.mock import patch, Mock
from decimal import Decimal
import novara_api as api
from dhw_alarm_storage import save_inactive_draft

class ReleaseTests(unittest.TestCase):
    def test_gate_denies_legacy_routes(self):
        with patch.dict("os.environ",{"NOVARA_CUSTOMER_RELEASE_ONLY":"1"}):
            for method,path in [("GET","/api/users"),("GET","/api/photos/a/content"),("POST","/api/systems"),("PUT","/api/photos/upload/a"),("GET","/api/settings/utilityapi")]:
                self.assertEqual(api.route_request(method,path,{})[0],403)
    def test_gate_allows_customer_routes(self):
        with patch.dict("os.environ",{"NOVARA_CUSTOMER_RELEASE_ONLY":"1"}):
            self.assertIsNone(api.customer_release_gate("GET","/api/readings",{}))
            self.assertIsNone(api.customer_release_gate("POST","/api/dhw/draft",{}))
    def test_binary_adapter_denied(self):
        with patch.dict("os.environ",{"NOVARA_CUSTOMER_RELEASE_ONLY":"1"}):
            event={"rawPath":"/api/photos/a/content","requestContext":{"http":{"method":"GET"}}}
            self.assertEqual(api.handle_lambda_event(event)["statusCode"],403)
    def test_storage_inactive(self):
        table=Mock()
        result=save_inactive_draft(table,{"low":110.5},"owner","user",{})
        item=table.put_item.call_args.kwargs["Item"]
        self.assertFalse(result["activated"])
        self.assertEqual(item["Settings"]["low"],Decimal("110.5"))
        self.assertFalse(item["NotificationsEnabled"])
        self.assertEqual(item["OwnerID"],"owner")
    def test_storage_rejects_errors(self):
        table=Mock()
        with self.assertRaises(ValueError):
            save_inactive_draft(table,{},"owner","user",{"system":["invalid"]})
        table.put_item.assert_not_called()
    def test_draft_requires_auth(self):
        with patch.object(api,"optional_auth_user",return_value=(None,None)):
            self.assertEqual(api.handle_dhw_draft_request({})[0],401)
    def test_draft_rejects_unassigned(self):
        with patch.object(api,"optional_auth_user",return_value=({"role":"owner"},None)):
            self.assertEqual(api.handle_dhw_draft_request({"action":"monitoring","systems":["example"]})[0],403)
