"""Users, preapproved, UtilityAPI settings, owners, mgmt companies, bills and sites require sign-in."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import lambda_function
import novara_api

USERS = {
    "aem-token": {"userId": "U1", "role": "aem", "status": "Active", "company": "AEM"},
    "sales-token": {"userId": "U2", "role": "sales", "status": "Active", "company": "AEM"},
    "owner-token": {"userId": "U3", "role": "owner", "status": "Active", "ownerId": "OWN1", "company": "Owner One"},
    "owner-unlinked-token": {"userId": "U6", "role": "owner", "status": "Active", "ownerId": "", "company": ""},
    "contractor-token": {"userId": "U4", "role": "contractor", "status": "Active", "company": "Fix It Plumbing"},
    "mgmt-token": {"userId": "U5", "role": "mgmt", "status": "Active", "company": "  crystal asset management "},
    "mgmt-other-token": {"userId": "U7", "role": "mgmt", "status": "Active", "company": "Other Mgmt"},
}

SITES = {
    "table": "NOVARASites",
    "count": 4,
    "sites": [
        {"siteId": "SITE001", "name": "Highlander", "ownerId": "OWN1", "owner": "OWN1", "mgmtCompany": "MGT001"},
        {"siteId": "SITE002", "name": "Vista", "ownerId": "OWN2", "owner": "OWN2", "mgmtCompany": "Crystal Asset Management"},
        {"siteId": "SITE003", "name": "Other", "ownerId": "OWN3", "owner": "OWN3", "mgmtCompany": "MGT009"},
        {"siteId": "SITE004", "name": "Owner Two", "ownerId": "OWN2", "owner": "OWN2", "mgmtCompany": ""},
    ],
}
MGMT = {
    "mgmtCompanies": [
        {"mgmtCompanyId": "MGT001", "name": "Crystal Asset Management"},
        {"mgmtCompanyId": "MGT009", "name": "Other Mgmt"},
    ]
}
OWNERS = {"owners": [{"ownerId": "OWN1", "name": "Owner One"}, {"ownerId": "OWN2", "name": "Owner Two"}]}
BILLS = {
    "count": 3,
    "bills": [
        {"recordId": "B1", "siteId": "SITE001"},
        {"recordId": "B2", "siteId": "SITE002"},
        {"recordId": "B3", "siteId": "SITE003"},
    ],
}
SETTINGS = {"ok": True, "settings": {"apiKeyConfigured": True, "apiKeyMasked": "\u2022\u2022\u2022\u20221234"}}


def fake_resolve(token):
    if token in USERS:
        return dict(USERS[token])
    raise PermissionError("Invalid or expired session")


def auth(token):
    return {"authorization": f"Bearer {token}"}


SITE_BODY = {"SiteID": "SITE001", "SiteName": "Highlander"}

ADMIN_ROUTES = (
    ("GET", "/api/users", None),
    ("GET", "/api/users/preapproved", None),
    ("POST", "/api/users/preapproved", {"Email": "new@example.com"}),
    ("DELETE", "/api/users/preapproved/new@example.com", None),
    ("GET", "/api/settings/utilityapi", None),
    ("PUT", "/api/settings/utilityapi", {"BaseUrl": "https://example.com"}),
)
DIRECTORY_READS = (("GET", "/api/owners", None), ("GET", "/api/mgmt-companies", None))
DIRECTORY_WRITES = (
    ("POST", "/api/owners", {"OwnerID": "OWN9", "Name": "Owner"}),
    ("PUT", "/api/owners", {"OwnerID": "OWN1", "Name": "Owner"}),
    ("PUT", "/api/owners/OWN1", {"Name": "Owner"}),
    ("DELETE", "/api/owners/OWN1", None),
    ("POST", "/api/mgmt-companies", {"MgmtCompanyID": "MGT099", "Name": "Mgmt"}),
    ("PUT", "/api/mgmt-companies", {"MgmtCompanyID": "MGT001", "Name": "Mgmt"}),
    ("PUT", "/api/mgmt-companies/MGT001", {"Name": "Mgmt"}),
)
BILL_READS = (("GET", "/api/utility-bills", None),)
BILL_WRITES = (
    ("POST", "/api/utility-bills", {"SiteID": "SITE001"}),
    ("PUT", "/api/utility-bills", {"RecordID": "B1", "SiteID": "SITE001"}),
)
SITE_ROUTES = (
    ("GET", "/api/sites", None),
    ("POST", "/api/sites", SITE_BODY),
    ("PUT", "/api/sites", SITE_BODY),
)
ALL_ROUTES = ADMIN_ROUTES + DIRECTORY_READS + DIRECTORY_WRITES + BILL_READS + BILL_WRITES + SITE_ROUTES


class DirectoryAuthTests(unittest.TestCase):
    def setUp(self):
        import test_novara_api

        real = getattr(test_novara_api, "_real_optional_auth_user", novara_api.optional_auth_user)
        ok = {"ok": True}
        self.patches = [
            patch.object(novara_api, "optional_auth_user", real),
            patch.object(novara_api, "resolve_session_token", side_effect=fake_resolve),
            patch.object(novara_api, "scan_sites", return_value=SITES),
            patch.object(novara_api, "scan_mgmt_companies", return_value=MGMT),
            patch.object(novara_api, "scan_owners", return_value=OWNERS),
            patch.object(novara_api, "find_user_by_id", return_value={}),
            patch.object(novara_api, "scan_users", return_value={"users": []}),
            patch.object(novara_api, "list_preapproved_emails", return_value=[]),
            patch.object(novara_api, "add_preapproved_email", return_value=ok),
            patch.object(novara_api, "remove_preapproved_email", return_value=ok),
            patch.object(novara_api, "get_utilityapi_settings", return_value=SETTINGS),
            patch.object(novara_api, "get_utilityapi_settings_item", return_value={}),
            patch.object(novara_api, "save_utilityapi_settings", return_value=SETTINGS),
            patch.object(novara_api, "scan_utility_bills", return_value=BILLS),
            patch.object(novara_api, "save_utility_bill", return_value=ok),
            patch.object(novara_api, "save_owner", return_value=ok),
            patch.object(novara_api, "delete_owner", return_value=ok),
            patch.object(novara_api, "save_mgmt_company", return_value=ok),
            patch.object(novara_api, "save_site", return_value=ok),
            patch.object(
                novara_api,
                "get_site_item",
                side_effect=lambda sid: next((s for s in SITES["sites"] if s["siteId"] == sid), None),
            ),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def call(self, route, token=None):
        method, path, body = route
        return novara_api.route_request(method, path, {}, body, headers=auth(token) if token else None)

    def assertStatus(self, expected, route, token=None):
        status, payload = self.call(route, token)
        self.assertEqual(status, expected, (route, token, payload))
        return payload

    def test_unauthenticated_requests_are_rejected(self):
        for route in ALL_ROUTES:
            with self.subTest(route=route[:2]):
                self.assertStatus(401, route)

    def test_invalid_session_is_rejected(self):
        for route in ALL_ROUTES:
            with self.subTest(route=route[:2]):
                self.assertStatus(401, route, "expired-token")

    def test_admin_routes_are_aem_only(self):
        for route in ADMIN_ROUTES:
            for token in ("sales-token", "owner-token", "contractor-token", "mgmt-token"):
                with self.subTest(route=route[:2], token=token):
                    self.assertStatus(403, route, token)
            with self.subTest(route=route[:2], token="aem-token"):
                status, payload = self.call(route, "aem-token")
                self.assertIn(status, (200, 201), (route, payload))

    def test_utilityapi_settings_never_return_full_key(self):
        payload = self.assertStatus(200, ADMIN_ROUTES[4], "aem-token")
        self.assertNotIn("apiKey", payload["settings"])

    def test_directory_reads_require_sign_in_and_are_scoped(self):
        for route in DIRECTORY_READS:
            for token in USERS:
                with self.subTest(route=route[:2], token=token):
                    self.assertStatus(200, route, token)
        for token in ("aem-token", "sales-token"):
            self.assertEqual(len(self.call(DIRECTORY_READS[0], token)[1]["owners"]), 2)
            self.assertEqual(len(self.call(DIRECTORY_READS[1], token)[1]["mgmtCompanies"]), 2)
        owners = self.call(DIRECTORY_READS[0], "owner-token")[1]["owners"]
        self.assertEqual([o["ownerId"] for o in owners], ["OWN1"])
        self.assertEqual(self.call(DIRECTORY_READS[0], "owner-unlinked-token")[1]["owners"], [])
        self.assertEqual(self.call(DIRECTORY_READS[0], "mgmt-token")[1]["owners"], [])
        companies = self.call(DIRECTORY_READS[1], "mgmt-token")[1]["mgmtCompanies"]
        self.assertEqual([c["mgmtCompanyId"] for c in companies], ["MGT001"])
        companies = self.call(DIRECTORY_READS[1], "mgmt-other-token")[1]["mgmtCompanies"]
        self.assertEqual([c["mgmtCompanyId"] for c in companies], ["MGT009"])
        self.assertEqual(self.call(DIRECTORY_READS[1], "owner-token")[1]["mgmtCompanies"], [])

    def test_directory_writes_are_aem_and_sales_only(self):
        for route in DIRECTORY_WRITES:
            for token in ("owner-token", "contractor-token", "mgmt-token"):
                with self.subTest(route=route[:2], token=token):
                    self.assertStatus(403, route, token)
            for token in ("aem-token", "sales-token"):
                with self.subTest(route=route[:2], token=token):
                    self.assertStatus(200, route, token)

    def test_sites_are_scoped_by_role(self):
        get = SITE_ROUTES[0]
        for token in ("aem-token", "sales-token"):
            self.assertEqual(self.assertStatus(200, get, token)["count"], 4)
        ids = [s["siteId"] for s in self.assertStatus(200, get, "owner-token")["sites"]]
        self.assertEqual(ids, ["SITE001"])
        self.assertEqual(self.assertStatus(200, get, "owner-unlinked-token")["sites"], [])
        ids = [s["siteId"] for s in self.assertStatus(200, get, "mgmt-token")["sites"]]
        self.assertEqual(ids, ["SITE001", "SITE002"])
        ids = [s["siteId"] for s in self.assertStatus(200, get, "mgmt-other-token")["sites"]]
        self.assertEqual(ids, ["SITE003"])
        self.assertEqual(self.assertStatus(200, get, "contractor-token")["sites"], [])

    def test_site_writes_respect_scope(self):
        for route in SITE_ROUTES[1:]:
            self.assertStatus(403, route, "contractor-token")
            self.assertStatus(403, route, "owner-unlinked-token")
            for token in ("aem-token", "sales-token"):
                self.assertStatus(200, route, token)
        self.assertStatus(403, ("POST", "/api/sites", SITE_BODY), "mgmt-token")
        self.assertStatus(200, ("PUT", "/api/sites", SITE_BODY), "mgmt-token")
        self.assertStatus(403, ("PUT", "/api/sites", {"SiteID": "SITE003", "SiteName": "Other"}), "mgmt-token")
        self.assertStatus(403, ("PUT", "/api/sites", {"SiteID": "SITE002", "SiteName": "Vista"}), "owner-token")
        self.assertStatus(200, ("PUT", "/api/sites", SITE_BODY), "owner-token")

    def test_mgmt_site_update_cannot_reassign_company(self):
        with patch.object(novara_api, "save_site", return_value={"ok": True}) as save:
            status, _ = self.call(
                ("PUT", "/api/sites", {"SiteID": "SITE001", "SiteName": "Highlander", "MgmtCompany": "MGT009"}),
                "mgmt-token",
            )
        self.assertEqual(status, 200)
        self.assertEqual(save.call_args.args[0]["MgmtCompany"], "MGT001")

    def test_bills_are_scoped(self):
        get = BILL_READS[0]
        for token in ("aem-token", "sales-token"):
            self.assertEqual(self.assertStatus(200, get, token)["count"], 3)
        bills = self.assertStatus(200, get, "owner-token")["bills"]
        self.assertEqual([b["recordId"] for b in bills], ["B1"])
        bills = self.assertStatus(200, get, "mgmt-token")["bills"]
        self.assertEqual([b["recordId"] for b in bills], ["B1", "B2"])
        self.assertStatus(403, get, "contractor-token")
        self.assertStatus(403, get, "owner-unlinked-token")
        for route in BILL_WRITES:
            for token in ("owner-token", "mgmt-token", "contractor-token"):
                self.assertStatus(403, route, token)
            self.assertStatus(200, route, "sales-token")

    def test_public_account_routes_stay_public(self):
        with patch.object(novara_api, "create_user_from_signup", return_value={"ok": True}):
            status, _ = novara_api.route_request("POST", "/api/users/signup", {}, {})
            self.assertEqual(status, 400)
            status, _ = novara_api.route_request("POST", "/api/users", {}, {})
            self.assertEqual(status, 400)
        status, _ = novara_api.route_request("POST", "/api/users/login", {}, {})
        self.assertEqual(status, 400)
        status, _ = novara_api.route_request("GET", "/api/users/session", {})
        self.assertEqual(status, 401)
        status, _ = novara_api.route_request("GET", "/api/users/session", {}, headers=auth("aem-token"))
        self.assertEqual(status, 200)

    def test_lambda_entry_enforces_sign_in(self):
        def call(method, path, token=None):
            event = {
                "requestContext": {"http": {"method": method, "path": path}},
                "rawPath": path,
                "headers": auth(token) if token else {},
            }
            return lambda_function.handler(event, None)["statusCode"]

        for path in ("/api/users", "/api/users/preapproved", "/api/settings/utilityapi",
                     "/api/owners", "/api/mgmt-companies", "/api/utility-bills", "/api/sites"):
            with self.subTest(path=path):
                self.assertEqual(call("GET", path), 401)
                self.assertEqual(call("GET", path, "aem-token"), 200)


if __name__ == "__main__":
    unittest.main()
