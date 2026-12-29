"""Leads routes require an active AEM or Sales session."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import lambda_function
import novara_api

USERS = {
    "aem-token": {"userId": "U1", "role": "aem", "status": "Active"},
    "sales-token": {"userId": "U2", "role": "sales", "status": "Active"},
    "owner-token": {"userId": "U3", "role": "owner", "status": "Active"},
    "contractor-token": {"userId": "U4", "role": "contractor", "status": "Active"},
    "mgmt-token": {"userId": "U5", "role": "mgmt", "status": "Active"},
}

FAKE_LEADS = {"table": "NOVARALeads", "count": 1, "leads": [{"leadId": "LD001", "companyName": "Vista Springs"}]}
LEAD_BODY = {"LeadID": "LD001", "CompanyName": "Vista Springs", "Stage": "New Lead"}


def fake_resolve(token):
    if token in USERS:
        return dict(USERS[token])
    raise PermissionError("Invalid or expired session")


def auth(token):
    return {"authorization": f"Bearer {token}"}


class LeadsAuthTests(unittest.TestCase):
    def setUp(self):
        # Another test module stubs optional_auth_user for legacy leads tests; use the real one.
        import test_novara_api

        real = getattr(test_novara_api, "_real_optional_auth_user", novara_api.optional_auth_user)
        self.patches = [
            patch.object(novara_api, "optional_auth_user", real),
            patch.object(novara_api, "resolve_session_token", side_effect=fake_resolve),
            patch.object(novara_api, "scan_leads", return_value=FAKE_LEADS),
            patch.object(novara_api, "save_lead", return_value={"ok": True, "lead": {"leadId": "LD001"}}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    ROUTES = (
        ("GET", "/api/leads", None),
        ("POST", "/api/leads", LEAD_BODY),
        ("PUT", "/api/leads", LEAD_BODY),
        ("PUT", "/api/leads/LD001", {"CompanyName": "Vista Springs"}),
    )

    def test_unauthenticated_requests_are_rejected(self):
        for method, path, body in self.ROUTES:
            with self.subTest(method=method, path=path):
                status, payload = novara_api.route_request(method, path, {}, body)
                self.assertEqual(status, 401)
                self.assertNotIn("leads", payload)

    def test_invalid_or_expired_session_is_rejected(self):
        for method, path, body in self.ROUTES:
            with self.subTest(method=method, path=path):
                status, _ = novara_api.route_request(method, path, {}, body, headers=auth("expired-token"))
                self.assertEqual(status, 401)

    def test_other_roles_are_forbidden(self):
        for token in ("owner-token", "contractor-token", "mgmt-token"):
            for method, path, body in self.ROUTES:
                with self.subTest(token=token, method=method, path=path):
                    status, payload = novara_api.route_request(method, path, {}, body, headers=auth(token))
                    self.assertEqual(status, 403)
                    self.assertNotIn("leads", payload)

    def test_aem_and_sales_are_allowed(self):
        for token in ("aem-token", "sales-token"):
            for method, path, body in self.ROUTES:
                with self.subTest(token=token, method=method, path=path):
                    status, payload = novara_api.route_request(method, path, {}, body, headers=auth(token))
                    self.assertEqual(status, 200, payload)

    def test_unauthenticated_write_does_not_save(self):
        with patch.object(novara_api, "save_lead") as save:
            status, _ = novara_api.route_request("POST", "/api/leads", {}, LEAD_BODY)
        self.assertEqual(status, 401)
        save.assert_not_called()

    def _lambda(self, method, path, headers=None, body=None):
        event = {
            "requestContext": {"http": {"method": method, "path": path}},
            "rawPath": path,
            "headers": headers or {},
        }
        if body is not None:
            event["body"] = json.dumps(body)
        return lambda_function.handler(event, None)

    def test_lambda_entry_requires_session(self):
        with patch.object(lambda_function, "_enrich_lead_list", side_effect=lambda r: r), \
                patch.object(lambda_function, "_persist_opportunity_links", side_effect=lambda e, r: r):
            self.assertEqual(self._lambda("GET", "/api/leads")["statusCode"], 401)
            self.assertEqual(self._lambda("POST", "/api/leads", body=LEAD_BODY)["statusCode"], 401)
            self.assertEqual(self._lambda("PUT", "/api/leads/LD001", body=LEAD_BODY)["statusCode"], 401)
            self.assertEqual(self._lambda("GET", "/api/leads", headers=auth("owner-token"))["statusCode"], 403)
            ok = self._lambda("GET", "/api/leads", headers=auth("aem-token"))
            self.assertEqual(ok["statusCode"], 200)
            self.assertEqual(json.loads(ok["body"])["count"], 1)


if __name__ == "__main__":
    unittest.main()
