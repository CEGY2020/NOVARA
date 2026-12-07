"""Regression tests for the customer read API. No AWS credentials required at runtime after import."""
import unittest
from unittest.mock import patch
import novara_api as api

class CustomerReadAccessTests(unittest.TestCase):
    def setUp(self):
        self.params = {"siteId":["site-a"],"systemId":["sys-a"],"days":["7"]}
        self.user = {"role":"owner","ownerId":"owner-a","status":"Active"}
        self.site = {"siteId":"site-a","ownerId":"owner-a"}
        self.system = {"systemId":"sys-a","siteId":"site-a"}
    def check(self,user,site,system,status,params=None,error=None):
        with patch.object(api,"optional_auth_user",return_value=(user,error)),              patch.object(api,"get_site_item",return_value=site),              patch.object(api,"get_system_item",return_value=system),              patch.object(api,"query_readings",return_value={"points":[]}) as query:
            result,_ = api.handle_readings_request(params or self.params,headers={})
            self.assertEqual(result,status)
            self.assertEqual(query.called,status==200)
    def test_unauthenticated(self):
        self.check(None,self.site,self.system,401)
    def test_invalid_token(self):
        self.check(None,self.site,self.system,401,error="invalid")
    def test_no_owner_assignment(self):
        self.check({"role":"owner"},self.site,self.system,403)
    def test_other_owner(self):
        self.check(self.user,{"ownerId":"owner-b"},self.system,403)
    def test_wrong_system_site(self):
        self.check(self.user,self.site,{"siteId":"site-b"},403)
    def test_missing_system(self):
        self.check(self.user,self.site,None,403)
    def test_missing_system_parameter(self):
        self.check(self.user,self.site,self.system,400,params={"siteId":["site-a"]})
    def test_assigned_system(self):
        self.check(self.user,self.site,self.system,200)
    def test_invalid_date_range(self):
        self.check(self.user,self.site,self.system,400,params={**self.params,"days":["99"]})
    def test_lists_require_session(self):
        with patch.object(api,"optional_auth_user",return_value=(None,None)),              patch.object(api,"scan_sites") as sites, patch.object(api,"scan_systems") as systems:
            self.assertEqual(api.handle_sites_request()[0],401)
            self.assertEqual(api.handle_systems_request()[0],401)
            sites.assert_not_called()
            systems.assert_not_called()
    def test_lists_require_owner_assignment(self):
        with patch.object(api,"optional_auth_user",return_value=({"role":"owner"},None)):
            self.assertEqual(api.handle_sites_request()[0],403)
            self.assertEqual(api.handle_systems_request()[0],403)

if __name__ == "__main__":
    unittest.main()
