"""Optima Pro Link onboarding jobs, scoped to the signed-in platform user.

Jobs are stored in the existing NOVARASettings table (SettingKey hash key):
  OPLJOB#<jobId>          one onboarding job
  OPLJOBSEQ#<YYYYMMDD>    daily counter used to mint OPL-JOB-YYYYMMDD-NNN ids

Every route requires a valid bearer session. A user sees and edits only the jobs
they submitted, whatever their role. The submitting
contractor/company is recorded as the job's primary assignee/owner.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import novara_api as api

JOB_PREFIX = "OPLJOB#"
SEQ_PREFIX = "OPLJOBSEQ#"
JOB_ID_RE = re.compile(r"^OPL-JOB-\d{8}-\d{3,6}$")
PROJECT_TYPES = ("AEM", "PHEEP")
STATUSES = ("Submitted", "In Progress", "On Hold", "Completed", "Closed", "Cancelled")
CLOSED_STATUSES = {"completed", "closed", "cancelled", "canceled", "lost"}
PLATFORM_TZ = ZoneInfo("America/Los_Angeles")

TEXT_FIELDS = {
    # api name: (stored name, max length, required)
    "company": ("Company", 160, True),
    "propertyName": ("PropertyName", 160, False),
    "propertyAddress": ("PropertyAddress", 250, True),
    "contactName": ("ContactName", 120, True),
    "contactEmail": ("ContactEmail", 160, True),
    "contactPhone": ("ContactPhone", 40, False),
    "notes": ("Notes", 2000, False),
}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FORM_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
FORM_DATA_MAX_BYTES = 60000
FORM_DATA_MAX_KEYS = 400
FORM_VALUE_MAX_LEN = 4000


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_key() -> str:
    return datetime.now(PLATFORM_TZ).strftime("%Y%m%d")


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _pick(body: dict, name: str):
    if name in body:
        return body[name]
    alt = name[0].upper() + name[1:]
    return body.get(alt)


def _table():
    api.ensure_settings_table()
    return api.dynamodb_table(api.SETTINGS_TABLE_NAME)


def _can_access(item: dict, user: dict) -> bool:
    user_id = _text(user.get("userId"))
    return bool(user_id) and _text(item.get("SubmittedByUserID")) == user_id


def normalize_job(item: dict) -> dict:
    status = _text(item.get("Status")) or "Submitted"
    return {
        "jobId": _text(item.get("JobID")),
        "company": _text(item.get("Company")),
        "projectType": _text(item.get("ProjectType")),
        "propertyName": _text(item.get("PropertyName")),
        "propertyAddress": _text(item.get("PropertyAddress")),
        "contactName": _text(item.get("ContactName")),
        "contactEmail": _text(item.get("ContactEmail")),
        "contactPhone": _text(item.get("ContactPhone")),
        "notes": _text(item.get("Notes")),
        "status": status,
        "open": status.lower() not in CLOSED_STATUSES,
        "assignee": _text(item.get("Assignee")) or _text(item.get("Company")),
        "assigneeUserId": _text(item.get("AssigneeUserID")),
        "submittedByUserId": _text(item.get("SubmittedByUserID")),
        "submittedByEmail": _text(item.get("SubmittedByEmail")),
        "submittedByName": _text(item.get("SubmittedByName")),
        "submittedByRole": _text(item.get("SubmittedByRole")),
        "createdAt": _text(item.get("CreatedAt")),
        "updatedAt": _text(item.get("UpdatedAt")),
        "formType": _text(item.get("FormType")),
        "formData": api.json_safe(_form_data_out(item.get("FormData"))),
    }


def _form_data_out(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _clean_form_value(value):
    """Return (cleaned, ok). Values are strings, booleans, numbers, or lists of strings."""
    if value is None:
        return "", True
    if isinstance(value, bool):
        return value, True
    if isinstance(value, (int, float)):
        return value, True
    if isinstance(value, str):
        return (value, len(value) <= FORM_VALUE_MAX_LEN)
    if isinstance(value, list):
        out = []
        for entry in value:
            if isinstance(entry, (dict, list)):
                return None, False
            text = _text(entry)
            if len(text) > FORM_VALUE_MAX_LEN:
                return None, False
            out.append(text)
        return out, True
    return None, False


def _validate(body: dict, *, partial: bool) -> tuple[dict, str | None]:
    if not isinstance(body, dict):
        return {}, "A JSON object is required."
    values: dict = {}
    for name, (stored, limit, required) in TEXT_FIELDS.items():
        raw = _pick(body, name)
        if raw is None:
            if required and not partial:
                return {}, f"{stored} is required."
            continue
        value = _text(raw)
        if required and not value:
            return {}, f"{stored} is required."
        if len(value) > limit:
            return {}, f"{stored} must be {limit} characters or fewer."
        if name == "contactEmail" and value and not EMAIL_RE.match(value):
            return {}, "Contact email is not valid."
        values[stored] = value

    raw_type = _pick(body, "projectType")
    if raw_type is None:
        if not partial:
            return {}, "Project type is required."
    else:
        project_type = _text(raw_type).upper()
        if project_type not in PROJECT_TYPES:
            return {}, "Project type must be AEM or PHEEP."
        values["ProjectType"] = project_type

    raw_status = _pick(body, "status")
    if raw_status is not None:
        status = _text(raw_status)
        match = next((s for s in STATUSES if s.lower() == status.lower()), None)
        if not match:
            return {}, "Status must be one of: " + ", ".join(STATUSES) + "."
        values["Status"] = match

    raw_form_type = _pick(body, "formType")
    if raw_form_type is not None:
        form_type = _text(raw_form_type).lower()
        if form_type and not FORM_TYPE_RE.match(form_type):
            return {}, "Form type is not valid."
        values["FormType"] = form_type

    raw_form_data = _pick(body, "formData")
    if raw_form_data is not None:
        if isinstance(raw_form_data, str):
            try:
                raw_form_data = json.loads(raw_form_data)
            except ValueError:
                return {}, "Form data must be an object."
        if not isinstance(raw_form_data, dict):
            return {}, "Form data must be an object."
        if len(raw_form_data) > FORM_DATA_MAX_KEYS:
            return {}, "Form data has too many fields."
        cleaned: dict = {}
        for key, value in raw_form_data.items():
            key = _text(key)
            if not key or len(key) > 80:
                return {}, "Form data contains an invalid field name."
            clean, ok = _clean_form_value(value)
            if not ok:
                return {}, f"Form field {key} is not valid."
            if isinstance(clean, float):
                from decimal import Decimal
                clean = Decimal(str(clean))
            cleaned[key] = clean
        if len(json.dumps(cleaned, default=str)) > FORM_DATA_MAX_BYTES:
            return {}, "Form data is too large."
        values["FormData"] = cleaned
    return values, None


def _scan_jobs() -> list[dict]:
    table = _table()
    items: list[dict] = []
    kwargs = {
        "FilterExpression": "begins_with(SettingKey, :prefix)",
        "ExpressionAttributeValues": {":prefix": JOB_PREFIX},
    }
    while True:
        page = table.scan(**kwargs)
        items.extend(page.get("Items", []))
        last = page.get("LastEvaluatedKey")
        if not last:
            break
        kwargs["ExclusiveStartKey"] = last
    return [api.json_safe(item) for item in items]


def _get_job_item(job_id: str) -> dict | None:
    item = _table().get_item(Key={"SettingKey": JOB_PREFIX + job_id}, ConsistentRead=True).get("Item")
    return api.json_safe(item) if item else None


def _next_sequence(day: str) -> int:
    response = _table().update_item(
        Key={"SettingKey": SEQ_PREFIX + day},
        UpdateExpression="ADD Seq :one",
        ExpressionAttributeValues={":one": 1},
        ReturnValues="UPDATED_NEW",
    )
    return int(response["Attributes"]["Seq"])


def list_jobs(user: dict, query: dict | None = None) -> tuple[int, dict]:
    include_closed = _text(((query or {}).get("includeClosed") or [""])[0]).lower() in ("1", "true", "yes")
    jobs = []
    for item in _scan_jobs():
        if not _can_access(item, user):
            continue
        job = normalize_job(item)
        if not include_closed and not job["open"]:
            continue
        jobs.append(job)
    jobs.sort(key=lambda j: (j["updatedAt"] or j["createdAt"], j["jobId"]), reverse=True)
    return 200, {"ok": True, "count": len(jobs), "jobs": jobs, "scope": "mine"}


def create_job(user: dict, body: dict) -> tuple[int, dict]:
    values, error = _validate(body or {}, partial=False)
    if error:
        return 400, {"error": error}
    day = _today_key()
    now = _now()
    table = _table()
    for _attempt in range(5):
        seq = _next_sequence(day)
        job_id = f"OPL-JOB-{day}-{seq:03d}"
        item = {
            "SettingKey": JOB_PREFIX + job_id,
            "RecordType": "OPLOnboardingJob",
            "JobID": job_id,
            "Status": "Submitted",
            **values,
            "Assignee": values.get("Company", ""),
            "AssigneeUserID": _text(user.get("userId")),
            "SubmittedByUserID": _text(user.get("userId")),
            "SubmittedByEmail": _text(user.get("email")).lower(),
            "SubmittedByName": _text(user.get("fullName")),
            "SubmittedByRole": _text(user.get("role")),
            "CreatedAt": now,
            "UpdatedAt": now,
        }
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(SettingKey)")
            return 201, {"ok": True, "job": normalize_job(item)}
        except Exception as exc:  # noqa: BLE001
            code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                raise
    return 409, {"error": "Could not allocate a job ID. Please try again."}


def get_job(user: dict, job_id: str) -> tuple[int, dict]:
    if not JOB_ID_RE.match(job_id):
        return 404, {"error": "Job not found."}
    item = _get_job_item(job_id)
    if not item or not _can_access(item, user):
        return 404, {"error": "Job not found."}
    return 200, {"ok": True, "job": normalize_job(item)}


def update_job(user: dict, job_id: str, body: dict) -> tuple[int, dict]:
    if not JOB_ID_RE.match(job_id):
        return 404, {"error": "Job not found."}
    item = _get_job_item(job_id)
    if not item or not _can_access(item, user):
        return 404, {"error": "Job not found."}
    values, error = _validate(body or {}, partial=True)
    if error:
        return 400, {"error": error}
    if not values:
        return 400, {"error": "No changes were provided."}
    values["UpdatedAt"] = _now()
    names = {f"#f{i}": key for i, key in enumerate(values)}
    attrs = {f":v{i}": value for i, value in enumerate(values.values())}
    expression = "SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(values)))
    response = _table().update_item(
        Key={"SettingKey": JOB_PREFIX + job_id},
        UpdateExpression=expression,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=attrs,
        ConditionExpression="attribute_exists(SettingKey)",
        ReturnValues="ALL_NEW",
    )
    return 200, {"ok": True, "job": normalize_job(api.json_safe(response.get("Attributes") or {}))}


def _job_id_from_path(path: str) -> str | None:
    marker = "/api/onboarding-jobs/"
    idx = path.find(marker)
    if idx < 0:
        return None
    rest = path[idx + len(marker):].strip("/")
    return rest or None


def route(method, path, headers=None, query=None, body=None):
    method = (method or "GET").upper()
    if method == "OPTIONS":
        return 204, {}
    user, error = api.optional_auth_user(headers)
    if error or not user:
        return 401, {"error": error or "Sign in to view onboarding jobs."}
    path = (path or "").split("?", 1)[0]
    job_id = _job_id_from_path(path)
    is_collection = job_id is None and path.rstrip("/").endswith("/api/onboarding-jobs")
    try:
        if is_collection:
            if method == "GET":
                return list_jobs(user, query)
            if method == "POST":
                return create_job(user, body or {})
            return 405, {"error": "Method not allowed"}
        if job_id is not None:
            if method == "GET":
                return get_job(user, job_id)
            if method in ("PUT", "PATCH"):
                return update_job(user, job_id, body or {})
            return 405, {"error": "Method not allowed"}
        return 404, {"error": "Unknown onboarding jobs path."}
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        return 500, {"error": "Onboarding jobs request failed.", "detail": str(exc)}
