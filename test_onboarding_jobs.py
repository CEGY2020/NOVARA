"""Offline tests for onboarding jobs: in-memory settings table, no AWS access."""
import copy
import types
import unittest
from decimal import Decimal

import novara_api as api
import onboarding_jobs as jobs


class ConditionalFail(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeTable:
    def __init__(self):
        self.items = {}

    def get_item(self, Key, **kwargs):
        item = self.items.get(Key["SettingKey"])
        return {"Item": copy.deepcopy(item)} if item else {}

    def scan(self, **kwargs):
        prefix = kwargs["ExpressionAttributeValues"][":prefix"]
        return {"Items": [copy.deepcopy(v) for k, v in self.items.items() if k.startswith(prefix)]}

    def update_item(self, Key, UpdateExpression, **kwargs):
        key = Key["SettingKey"]
        item = self.items.get(key)
        if "ADD Seq" in UpdateExpression:
            item = item or {"SettingKey": key}
            item["Seq"] = Decimal(int(item.get("Seq", 0)) + 1)
            self.items[key] = item
            return {"Attributes": {"Seq": item["Seq"]}}
        if item is None:
            raise ConditionalFail()
        for alias, field in kwargs["ExpressionAttributeNames"].items():
            item[field] = kwargs["ExpressionAttributeValues"][":v" + alias[2:]]
        return {"Attributes": copy.deepcopy(item)}

    def put_item(self, Item, ConditionExpression=None):
        key = Item["SettingKey"]
        if ConditionExpression and key in self.items:
            raise ConditionalFail()
        self.items[key] = copy.deepcopy(Item)


CONTRACTOR = {"userId": "U-1", "email": "c@example.com", "fullName": "Casey Contractor", "role": "contractor"}
OTHER = {"userId": "U-2", "email": "o@example.com", "fullName": "Other Owner", "role": "owner"}
FORM = {"company": "Casey Plumbing", "projectType": "AEM", "propertyAddress": "1 Main St", "contactName": "Pat", "contactEmail": "pat@example.com"}


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.table = FakeTable()
        self.users = {"tok-1": CONTRACTOR, "tok-2": OTHER}
        self.orig = (api.ensure_settings_table, api.dynamodb_table, api.optional_auth_user)
        api.ensure_settings_table = lambda: "settings"
        api.dynamodb_table = lambda name=None: self.table

        def auth(headers):
            token = api._bearer_token_from_headers(headers)
            if not token:
                return None, None
            user = self.users.get(token)
            return (user, None) if user else (None, "Invalid or expired session")

        api.optional_auth_user = auth

    def tearDown(self):
        api.ensure_settings_table, api.dynamodb_table, api.optional_auth_user = self.orig

    def call(self, method, path, token=None, body=None, query=None):
        headers = {"Authorization": "Bearer " + token} if token else {}
        return jobs.route(method, path, headers=headers, query=query, body=body)

    def test_requires_sign_in(self):
        self.assertEqual(self.call("GET", "/api/onboarding-jobs")[0], 401)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", body=FORM)[0], 401)
        self.assertEqual(self.call("GET", "/api/onboarding-jobs", token="bad")[0], 401)

    def test_create_assigns_id_and_owner(self):
        status, payload = self.call("POST", "/api/onboarding-jobs", "tok-1", FORM)
        self.assertEqual(status, 201)
        job = payload["job"]
        self.assertRegex(job["jobId"], r"^OPL-JOB-\d{8}-001$")
        self.assertEqual(job["assignee"], "Casey Plumbing")
        self.assertEqual(job["assigneeUserId"], "U-1")
        self.assertEqual(job["status"], "Submitted")
        status, payload = self.call("POST", "/api/onboarding-jobs", "tok-1", FORM)
        self.assertTrue(payload["job"]["jobId"].endswith("-002"))

    def test_list_is_scoped_to_user(self):
        self.call("POST", "/api/onboarding-jobs", "tok-1", FORM)
        self.call("POST", "/api/onboarding-jobs", "tok-2", dict(FORM, company="Other Co"))
        status, payload = self.call("GET", "/api/onboarding-jobs", "tok-1")
        self.assertEqual(status, 200)
        self.assertEqual([j["company"] for j in payload["jobs"]], ["Casey Plumbing"])
        other_id = self.call("GET", "/api/onboarding-jobs", "tok-2")[1]["jobs"][0]["jobId"]
        self.assertEqual(self.call("GET", "/api/onboarding-jobs/" + other_id, "tok-1")[0], 404)
        self.assertEqual(self.call("PUT", "/api/onboarding-jobs/" + other_id, "tok-1", {"notes": "x"})[0], 404)

    def test_update_and_closed_filter(self):
        job_id = self.call("POST", "/api/onboarding-jobs", "tok-1", FORM)[1]["job"]["jobId"]
        status, payload = self.call("PUT", "/api/onboarding-jobs/" + job_id, "tok-1", {"notes": "Updated", "status": "completed"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["job"]["notes"], "Updated")
        self.assertEqual(payload["job"]["status"], "Completed")
        self.assertFalse(payload["job"]["open"])
        self.assertEqual(self.call("GET", "/api/onboarding-jobs", "tok-1")[1]["count"], 0)
        self.assertEqual(self.call("GET", "/api/onboarding-jobs", "tok-1", query={"includeClosed": ["1"]})[1]["count"], 1)
        self.assertEqual(self.call("PUT", "/api/onboarding-jobs/" + job_id, "tok-1", {"status": "Nope"})[0], 400)

    def test_validation(self):
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, company=""))[0], 400)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, projectType="HVAC"))[0], 400)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, contactEmail="bad"))[0], 400)
        self.assertEqual(self.call("DELETE", "/api/onboarding-jobs", "tok-1")[0], 405)
        self.assertEqual(self.call("OPTIONS", "/api/onboarding-jobs")[0], 204)


    def test_form_type_and_form_data_round_trip(self):
        form_data = {
            "company": "Casey Plumbing",
            "showers": "48",
            "sensorPoints": ["Flow", "Gas"],
            "mechanicalRoomPhotos": True,
            "occupancy": 92.5,
        }
        status, payload = self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, formType="multifamily-dhw", formData=form_data))
        self.assertEqual(status, 201)
        job = payload["job"]
        self.assertEqual(job["formType"], "multifamily-dhw")
        self.assertEqual(job["formData"]["showers"], "48")
        self.assertEqual(job["formData"]["sensorPoints"], ["Flow", "Gas"])
        self.assertTrue(job["formData"]["mechanicalRoomPhotos"])
        self.assertEqual(job["formData"]["occupancy"], 92.5)
        status, payload = self.call("GET", "/api/onboarding-jobs/" + job["jobId"], "tok-1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["job"]["formType"], "multifamily-dhw")
        self.assertEqual(payload["job"]["formData"]["showers"], "48")
        listed = self.call("GET", "/api/onboarding-jobs", "tok-1")[1]["jobs"][0]
        self.assertEqual(listed["formType"], "multifamily-dhw")

        status, payload = self.call("PUT", "/api/onboarding-jobs/" + job["jobId"], "tok-1", {"formData": {"showers": "50"}, "formType": "pool-heating"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["job"]["formType"], "pool-heating")
        self.assertEqual(payload["job"]["formData"], {"showers": "50"})
        # Updating other fields leaves the form answers alone.
        status, payload = self.call("PUT", "/api/onboarding-jobs/" + job["jobId"], "tok-1", {"notes": "keep form"})
        self.assertEqual(payload["job"]["formData"], {"showers": "50"})
        self.assertEqual(payload["job"]["notes"], "keep form")

    def test_legacy_jobs_have_empty_form_fields(self):
        job = self.call("POST", "/api/onboarding-jobs", "tok-1", FORM)[1]["job"]
        self.assertEqual(job["formType"], "")
        self.assertEqual(job["formData"], {})

    def test_form_data_validation(self):
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, formType="Bad Type!"))[0], 400)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, formData=["x"]))[0], 400)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, formData={"a": {"nested": 1}}))[0], 400)
        self.assertEqual(self.call("POST", "/api/onboarding-jobs", "tok-1", dict(FORM, formData={"a": "x" * 4001}))[0], 400)


if __name__ == "__main__":
    unittest.main()
