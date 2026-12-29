"""Shared NOVARA DynamoDB API helpers (local server + Amplify Lambda)."""

from __future__ import annotations

import base64
import hashlib
import html
import json
from pool_engine.engine import recommend_heater_schedule
from pool_engine.models import PoolConfig
import logging
import os
import re
import secrets
import traceback
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode

TABLE_NAME = os.environ.get("NOVARA_READINGS_TABLE", "NOVARAReadings")
SITES_TABLE_NAME = os.environ.get("NOVARA_SITES_TABLE", "NOVARASites")
SYSTEMS_TABLE_NAME = os.environ.get("NOVARA_SYSTEMS_TABLE", "NOVARASystems")
PHOTOS_TABLE_NAME = os.environ.get("NOVARA_PHOTOS_TABLE", "NOVARAPhotos")
PHOTOS_BUCKET_NAME = (os.environ.get("NOVARA_PHOTOS_BUCKET") or "").strip()
PHOTOS_LOCAL_DIR = os.environ.get(
    "NOVARA_PHOTOS_LOCAL_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".novara-photos"),
)
OWNERS_TABLE_NAME = os.environ.get("NOVARA_OWNERS_TABLE", "NOVARAOwners")
OWNER_STATUSES = ("Active", "Inactive")
DEFAULT_OWNER_STATUS = "Active"
OWNER_LINKED_SITES_ERROR = (
    "This owner is still linked to one or more sites. Reassign those sites first."
)
MGMT_COMPANIES_TABLE_NAME = os.environ.get(
    "NOVARA_MGMT_COMPANIES_TABLE", "NOVARAMgmtCompanies"
)
LEADS_TABLE_NAME = os.environ.get("NOVARA_LEADS_TABLE", "NOVARALeads")
USERS_TABLE_NAME = os.environ.get("NOVARA_USERS_TABLE", "NOVARAUsers")
PREAPPROVED_TABLE_NAME = os.environ.get(
    "NOVARA_PREAPPROVED_TABLE", "NOVARAPreapprovedEmails"
)
SETTINGS_TABLE_NAME = os.environ.get("NOVARA_SETTINGS_TABLE", "NOVARASettings")
UTILITY_BILLS_TABLE_NAME = os.environ.get(
    "NOVARA_UTILITY_BILLS_TABLE", "NOVARAUtilityBills"
)
DEFAULT_SITE_ID = "SITE001"
MAX_POINTS = int(os.environ.get("NOVARA_MAX_CHART_POINTS", "720"))
ADMIN_ALERT_EMAIL = (
    os.environ.get("NOVARA_ADMIN_ALERT_EMAIL") or "steve@cegy.us"
).strip().lower()
SES_FROM_EMAIL = (
    os.environ.get("NOVARA_SES_FROM_EMAIL") or ADMIN_ALERT_EMAIL or "steve@cegy.us"
).strip()
APP_BASE_URL = (os.environ.get("NOVARA_APP_BASE_URL") or "").rstrip("/")
_LOGGER = logging.getLogger("novara_api")

SYSTEM_TYPES = ("DHW", "Pool", "HVAC")
SITE_STATUSES = ("Online", "Offline", "Needs Review")
SYSTEM_RECORD_TYPES = ("DHW", "Pool", "HVAC", "Boiler")
SYSTEM_RECORD_STATUSES = ("Online", "Offline", "Needs Review", "Maintenance")
PHOTO_TYPES = ("Property", "System", "Equipment", "Nameplate", "Other")
PHOTO_CONTENT_TYPES = (
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/heic",
    "image/heif",
)
PRESIGNED_UPLOAD_TTL_SECONDS = int(
    os.environ.get("NOVARA_PHOTOS_UPLOAD_TTL", "900")
)
PRESIGNED_VIEW_TTL_SECONDS = int(
    os.environ.get("NOVARA_PHOTOS_VIEW_TTL", "3600")
)
LEAD_SOURCES = (
    "Carlos",
    "Cam",
    "Cold Call",
    "Katia",
    "PHEEP",
    "Steve",
    "Referral",
    "Website",
    "Rinnai",
    "Trade Show",
    "Other",
)
LEAD_SYSTEM_TYPES = ("DHW NG", "DHW kW", "Pool", "HVAC", "Other")
LEAD_STAGES = (
    "New Lead",
    "Contacted",
    "Qualified",
    "Proposal Sent",
    "Won",
    "Lost",
)
USER_ROLES = ("aem", "owner", "mgmt", "contractor", "sales")
USER_STATUSES = ("Pending", "Active", "Rejected", "OnHold")
USER_ROLE_LABELS = {
    "aem": "AEM",
    "owner": "Owner",
    "mgmt": "Management Company",
    "contractor": "Contractor",
    "sales": "Sales",
}
# Seed emails for NOVARAPreapprovedEmails (lowercase).
# Override/extend via NOVARA_PREAPPROVED_EMAILS (comma-separated).
_DEFAULT_PREAPPROVED_EMAILS = (
    "steve@aemenergy.com",
    "admin@novara.com",
    "ops@novara.com",
)
_PREAPPROVED_SEED_MARKER = "__novara_seeded__"


def _env_preapproved_emails() -> frozenset[str]:
    raw = (os.environ.get("NOVARA_PREAPPROVED_EMAILS") or "").strip()
    if not raw:
        return frozenset(_DEFAULT_PREAPPROVED_EMAILS)
    emails = {part.strip().lower() for part in raw.split(",") if part.strip()}
    return frozenset(emails) if emails else frozenset(_DEFAULT_PREAPPROVED_EMAILS)


# Backward-compatible snapshot used by tests / env-only fallbacks.
PREAPPROVED_EMAILS = _env_preapproved_emails()
PASSWORD_HASH_ITERATIONS = 120_000
# Browser sessions stay valid for 30 days (Remember me / localStorage).
SESSION_TTL_SECONDS = int(os.environ.get("NOVARA_SESSION_TTL_SECONDS", str(30 * 24 * 3600)))
_USER_ID_PATTERN = re.compile(r"^USR(\d+)$", re.IGNORECASE)
_BILL_ID_PATTERN = re.compile(r"^BILL(\d+)$", re.IGNORECASE)
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
UTILITYAPI_SETTING_KEY = "utilityapi"
DEFAULT_UTILITYAPI_BASE_URL = "https://utilityapi.com/api/v2"
UTILITY_USAGE_UNITS = (
    "kWh",
    "therms",
    "CCF",
    "MCF",
    "gallons",
    "kW",
    "other",
)

_systems_table_ready = False
_photos_table_ready = False
_owners_table_ready = False
_mgmt_companies_table_ready = False
_leads_table_ready = False
_users_table_ready = False
_preapproved_table_ready = False
_settings_table_ready = False
_utility_bills_table_ready = False
_readings_table_ready = False
# Multi-system readings use TimestampUTC sort keys like 2026-08-05T07:00:00Z#SYS001
_READING_SORT_SYSTEM_RE = re.compile(r"#(SYS\d+)$", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_aws_env() -> None:
    """Drop placeholder/invalid session tokens that break long-term IAM keys."""
    access_key = (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
    session_token = (os.environ.get("AWS_SESSION_TOKEN") or "").strip()
    if not session_token:
        os.environ.pop("AWS_SESSION_TOKEN", None)
        return
    if access_key.startswith("AKIA") or len(session_token) < 100:
        os.environ.pop("AWS_SESSION_TOKEN", None)


def dynamodb_resource():
    import boto3

    sanitize_aws_env()
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if region:
        region = region.strip()
    if not region:
        # Lambda always provides AWS_REGION; local/dev must set it explicitly.
        raise RuntimeError(
            "AWS_REGION (or AWS_DEFAULT_REGION) must be set to query DynamoDB."
        )
    return boto3.resource("dynamodb", region_name=region)


def dynamodb_table(table_name: str = TABLE_NAME):
    return dynamodb_resource().Table(table_name)


def reading_sort_key(timestamp_utc: str, system_id: str | None) -> str:
    """Build DynamoDB TimestampUTC sort key; append #SystemID when present."""
    ts = (timestamp_utc or "").strip()
    system = (system_id or "").strip().upper()
    if system:
        return f"{ts}#{system}"
    return ts


def split_reading_sort_key(sort_key: str) -> tuple[str, str | None]:
    """Split ``{iso}#{SystemID}`` back into timestamp + system (or plain iso)."""
    text = "" if sort_key is None else str(sort_key)
    match = _READING_SORT_SYSTEM_RE.search(text)
    if not match:
        return text, None
    return text[: match.start()], match.group(1).upper()


def ensure_readings_table() -> str:
    """Create NOVARAReadings if missing (pay-per-request, SiteID + TimestampUTC)."""
    global _readings_table_ready
    if _readings_table_ready:
        return TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=TABLE_NAME)
        _readings_table_ready = True
        return TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "SiteID", "AttributeType": "S"},
                {"AttributeName": "TimestampUTC", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "SiteID", "KeyType": "HASH"},
                {"AttributeName": "TimestampUTC", "KeyType": "RANGE"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _readings_table_ready = True
    return TABLE_NAME


def json_safe(value: Any) -> Any:
    """Convert DynamoDB types (Decimal, sets, etc.) into JSON-serializable values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    return str(value)


def first_present(item: dict, keys: tuple[str, ...], default=None):
    for key in keys:
        if key in item and item[key] is not None and item[key] != "":
            return item[key]
    return default


def systems_count(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        return len(value)
    if isinstance(value, dict):
        return len(value)
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def normalize_system_type(value) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    lower = text.lower()
    if text in SYSTEM_RECORD_TYPES or text in SYSTEM_TYPES:
        return text
    if "pool" in lower:
        return "Pool"
    if "hvac" in lower:
        return "HVAC"
    if "boiler" in lower:
        return "Boiler"
    if "dhw" in lower or "domestic" in lower or "hot water" in lower:
        return "DHW"
    return text


def ensure_systems_table() -> str:
    """Create NOVARASystems if missing (pay-per-request, SystemID hash key)."""
    global _systems_table_ready
    if _systems_table_ready:
        return SYSTEMS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=SYSTEMS_TABLE_NAME)
        _systems_table_ready = True
        return SYSTEMS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=SYSTEMS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "SystemID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "SystemID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=SYSTEMS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _systems_table_ready = True
    return SYSTEMS_TABLE_NAME


def normalize_system(item: dict, *, site_name: str | None = None) -> dict:
    system_id = first_present(item, ("SystemID", "systemId", "system_id", "id"))
    site_id = first_present(item, ("SiteID", "siteId", "site_id"), default="")
    name = first_present(
        item,
        ("SystemName", "systemName", "Name", "name"),
        default=system_id or "Unknown system",
    )
    system_type = normalize_system_type(
        first_present(item, ("SystemType", "systemType", "system_type"), default="")
    )
    status = first_present(
        item,
        ("Status", "status", "SystemStatus", "systemStatus"),
        default="Online",
    )
    equipment_raw = first_present(
        item,
        ("EquipmentCount", "equipmentCount", "equipment_count", "Equipment"),
        default=0,
    )
    equipment = systems_count(equipment_raw)
    if equipment is None:
        equipment = 0
    install_date = first_present(
        item, ("InstallDate", "installDate", "install_date"), default=""
    )
    notes = first_present(item, ("Notes", "notes"), default="")
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at", "LastUpdate", "lastUpdate"),
        default="",
    )
    resolved_site_name = site_name
    if resolved_site_name is None:
        resolved_site_name = first_present(
            item, ("SiteName", "siteName", "site_name"), default=""
        )
    return {
        "systemId": "" if system_id is None else str(system_id),
        "siteId": "" if site_id is None else str(site_id),
        "siteName": str(resolved_site_name or ""),
        "systemName": str(name),
        "name": str(name),
        "systemType": system_type,
        "status": str(status),
        "equipmentCount": equipment,
        "installDate": str(install_date or ""),
        "notes": str(notes or ""),
        "updatedAt": str(updated_at or ""),
        "lastUpdate": str(updated_at or ""),
    }


def derive_site_status_from_systems(statuses: list[str] | tuple[str, ...]) -> str | None:
    """
    Roll up linked system statuses into a site Status (SITE_STATUSES).

    Priority: Offline > Needs Review (incl. Maintenance) > Online.
    Returns None when there are no systems to derive from.
    """
    if not statuses:
        return None
    normalized = [str(status or "").strip() for status in statuses if str(status or "").strip()]
    if not normalized:
        return None
    lowered = [status.lower() for status in normalized]
    if any("offline" in status or "critical" in status for status in lowered):
        return "Offline"
    if any(
        "review" in status
        or "maintenance" in status
        or "warn" in status
        or "alarm" in status
        for status in lowered
    ):
        return "Needs Review"
    if any(
        "online" in status or status in ("ok", "normal") for status in lowered
    ):
        return "Online"
    return "Needs Review"


def summarize_systems_by_site() -> dict[str, dict]:
    """Return {SiteID: {"count": int, "statuses": [str, ...]}} from NOVARASystems."""
    ensure_systems_table()
    table = dynamodb_table(SYSTEMS_TABLE_NAME)
    summary: dict[str, dict] = {}
    scan_kwargs = {
        "ProjectionExpression": "SiteID, #status",
        "ExpressionAttributeNames": {"#status": "Status"},
    }
    while True:
        response = table.scan(**scan_kwargs)
        for item in response.get("Items", []):
            site_id = item.get("SiteID")
            if not site_id:
                continue
            key = str(site_id)
            bucket = summary.setdefault(key, {"count": 0, "statuses": []})
            bucket["count"] += 1
            status = item.get("Status")
            if status is not None and str(status).strip():
                bucket["statuses"].append(str(status).strip())
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return summary


def count_systems_by_site() -> dict[str, int]:
    """Return {SiteID: count} from NOVARASystems."""
    return {
        site_id: int(info.get("count") or 0)
        for site_id, info in summarize_systems_by_site().items()
    }


def scan_systems() -> dict:
    ensure_systems_table()
    table = dynamodb_table(SYSTEMS_TABLE_NAME)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    site_names: dict[str, str] = {}
    try:
        sites_payload = scan_sites(include_system_counts=False)
        for site in sites_payload.get("sites") or []:
            site_id = site.get("siteId")
            if site_id:
                site_names[str(site_id)] = site.get("name") or site.get("siteName") or ""
    except Exception:  # noqa: BLE001
        traceback.print_exc()

    systems = [
        normalize_system(
            json_safe(item),
            site_name=site_names.get(str(first_present(item, ("SiteID", "siteId"), default=""))),
        )
        for item in items
    ]
    systems.sort(
        key=lambda row: (
            (row.get("siteName") or "").lower(),
            (row.get("systemName") or "").lower(),
            (row.get("systemId") or "").lower(),
        )
    )
    return {
        "table": SYSTEMS_TABLE_NAME,
        "count": len(systems),
        "systems": systems,
    }


def parse_system_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming system create/update payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    system_id = _as_text(
        body.get("SystemID") if "SystemID" in body else body.get("systemId")
    )
    site_id = _as_text(body.get("SiteID") if "SiteID" in body else body.get("siteId"))
    system_name = _as_text(
        body.get("SystemName") if "SystemName" in body else body.get("systemName")
    )
    if not system_id:
        return None, "SystemID is required"
    if not site_id:
        return None, "SiteID is required"
    if not system_name:
        return None, "SystemName is required"
    if len(system_id) > 64:
        return None, "SystemID must be 64 characters or fewer"
    if len(site_id) > 64:
        return None, "SiteID must be 64 characters or fewer"

    system_type = _as_text(
        body.get("SystemType") if "SystemType" in body else body.get("systemType")
    )
    if system_type:
        system_type = normalize_system_type(system_type)
        if system_type not in SYSTEM_RECORD_TYPES:
            return None, "SystemType must be one of: " + ", ".join(SYSTEM_RECORD_TYPES)
    else:
        return None, "SystemType is required"

    status = _as_text(body.get("Status") if "Status" in body else body.get("status"))
    if status and status not in SYSTEM_RECORD_STATUSES:
        return None, "Status must be one of: " + ", ".join(SYSTEM_RECORD_STATUSES)

    equipment_raw = (
        body.get("EquipmentCount")
        if "EquipmentCount" in body
        else body.get("equipmentCount")
    )
    equipment = 0
    if equipment_raw is not None and equipment_raw != "":
        try:
            equipment = int(equipment_raw)
        except (TypeError, ValueError):
            return None, "EquipmentCount must be a number"
        if equipment < 0:
            return None, "EquipmentCount must be zero or greater"

    install_date = _as_text(
        body.get("InstallDate") if "InstallDate" in body else body.get("installDate")
    )
    notes = _as_text(body.get("Notes") if "Notes" in body else body.get("notes"))

    # Confirm the linked site exists in NOVARASites.
    linked = get_site_item(site_id)
    if linked is None:
        return None, f"SiteID '{site_id}' was not found in {SITES_TABLE_NAME}"

    item = {
        "SystemID": system_id,
        "SiteID": site_id,
        "SystemName": system_name,
        "SystemType": system_type,
        "Status": status or "Online",
        "EquipmentCount": equipment,
        "InstallDate": install_date,
        "Notes": notes,
        "UpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "SiteName": linked.get("name") or linked.get("siteName") or "",
    }
    return item, None


def get_system_item(system_id: str) -> dict | None:
    """Fetch one system by SystemID, or None if missing."""
    if not system_id:
        return None
    ensure_systems_table()
    table = dynamodb_table(SYSTEMS_TABLE_NAME)
    response = table.get_item(Key={"SystemID": system_id})
    item = response.get("Item")
    if not item:
        return None
    return normalize_system(json_safe(item))


def save_system(item: dict, *, mode: str = "upsert") -> dict:
    """Write a system to DynamoDB. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    ensure_systems_table()
    table = dynamodb_table(SYSTEMS_TABLE_NAME)

    previous_site_id = ""
    if mode in ("update", "upsert"):
        try:
            existing = table.get_item(Key={"SystemID": item["SystemID"]}).get("Item") or {}
            previous_site_id = str(existing.get("SiteID") or "")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    kwargs = {"Item": item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(SystemID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(SystemID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(f"SystemID '{item['SystemID']}' already exists") from exc
            if mode == "update":
                raise LookupError(f"SystemID '{item['SystemID']}' was not found") from exc
        raise

    # Keep linked site Systems count + Status in sync with NOVARASystems.
    site_ids = {str(item.get("SiteID") or "")}
    if previous_site_id:
        site_ids.add(previous_site_id)
    for site_id in site_ids:
        if not site_id:
            continue
        try:
            _sync_site_from_systems(site_id)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    return {
        "ok": True,
        "table": SYSTEMS_TABLE_NAME,
        "system": normalize_system(item, site_name=item.get("SiteName")),
    }


def delete_system(system_id: str) -> dict:
    """Delete a system from NOVARASystems and refresh the linked site."""
    from botocore.exceptions import ClientError

    system_id = _as_text(system_id)
    if not system_id:
        raise ValueError("SystemID is required")

    ensure_systems_table()
    table = dynamodb_table(SYSTEMS_TABLE_NAME)
    existing = table.get_item(Key={"SystemID": system_id}).get("Item")
    if not existing:
        raise LookupError(f"SystemID '{system_id}' was not found")

    site_id = str(existing.get("SiteID") or "")
    try:
        table.delete_item(
            Key={"SystemID": system_id},
            ConditionExpression="attribute_exists(SystemID)",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            raise LookupError(f"SystemID '{system_id}' was not found") from exc
        raise

    if site_id:
        try:
            _sync_site_from_systems(site_id)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    return {
        "ok": True,
        "table": SYSTEMS_TABLE_NAME,
        "deleted": True,
        "systemId": system_id,
        "siteId": site_id,
    }


def photos_storage_mode() -> str:
    """Return 's3' when a bucket is configured, otherwise 'local'."""
    return "s3" if PHOTOS_BUCKET_NAME else "local"


def s3_client():
    import boto3

    sanitize_aws_env()
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if region:
        region = region.strip()
    if not region:
        raise RuntimeError(
            "AWS_REGION (or AWS_DEFAULT_REGION) must be set to use S3 photo storage."
        )
    return boto3.client("s3", region_name=region)


def ensure_photos_table() -> str:
    """Create NOVARAPhotos if missing (pay-per-request, PhotoID hash + SiteID GSI)."""
    global _photos_table_ready
    if _photos_table_ready:
        return PHOTOS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=PHOTOS_TABLE_NAME)
        _photos_table_ready = True
        return PHOTOS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=PHOTOS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "PhotoID", "AttributeType": "S"},
                {"AttributeName": "SiteID", "AttributeType": "S"},
                {"AttributeName": "SystemID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PhotoID", "KeyType": "HASH"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "SiteID-index",
                    "KeySchema": [
                        {"AttributeName": "SiteID", "KeyType": "HASH"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "SystemID-index",
                    "KeySchema": [
                        {"AttributeName": "SystemID", "KeyType": "HASH"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=PHOTOS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _photos_table_ready = True
    return PHOTOS_TABLE_NAME


def _safe_filename(name: str) -> str:
    text = _as_text(name) or "photo"
    text = text.replace("\\", "/").split("/")[-1]
    text = _SAFE_FILENAME_RE.sub("-", text).strip(".-")
    if not text:
        text = "photo"
    return text[:120]


def _normalize_photo_content_type(value: str | None) -> str:
    content_type = _as_text(value).lower()
    # Strip parameters such as "image/jpeg; charset=binary".
    if ";" in content_type:
        content_type = content_type.split(";", 1)[0].strip()
    if content_type == "image/jpg":
        content_type = "image/jpeg"
    if content_type not in PHOTO_CONTENT_TYPES:
        return ""
    return content_type


def _guess_photo_content_type(
    filename: str | None = None, content_type: str | None = None
) -> str:
    """Prefer an explicit MIME type; fall back to the file extension."""
    normalized = _normalize_photo_content_type(content_type)
    if normalized:
        return normalized
    ext = os.path.splitext(_as_text(filename))[1].lower()
    by_ext = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
    }
    return by_ext.get(ext, "")


def _header_content_type(headers: dict | None) -> str:
    if not isinstance(headers, dict):
        return ""
    for key, value in headers.items():
        if str(key).lower() == "content-type":
            return _as_text(value)
    return ""


def is_multipart_content_type(content_type: str | None) -> bool:
    return "multipart/form-data" in _as_text(content_type).lower()


def parse_multipart_form(
    body: bytes, content_type: str
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Parse multipart/form-data into text fields and file parts."""
    ctype = _as_text(content_type)
    if not is_multipart_content_type(ctype):
        raise ValueError("Content-Type must be multipart/form-data")
    if not isinstance(body, (bytes, bytearray)):
        body = b""
    header = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    message = BytesParser(policy=policy.default).parsebytes(header + bytes(body))
    fields: dict[str, str] = {}
    files: list[dict[str, Any]] = []
    if not message.is_multipart():
        return fields, files
    for part in message.iter_parts():
        disposition = part.get_content_disposition()
        if disposition not in (None, "form-data", "inline", "attachment"):
            continue
        name = part.get_param("name", header="content-disposition") or ""
        name = str(name).strip()
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        if payload is None:
            payload = b""
        elif isinstance(payload, str):
            payload = payload.encode("utf-8")
        if filename:
            files.append(
                {
                    "name": name or "file",
                    "filename": str(filename),
                    "content_type": part.get_content_type() or "",
                    "data": bytes(payload),
                }
            )
            continue
        charset = part.get_content_charset() or "utf-8"
        fields[name] = bytes(payload).decode(charset, errors="replace")
    return fields, files


def _new_photo_id() -> str:
    return "PHO" + secrets.token_hex(6).upper()


def _photo_s3_key(site_id: str, system_id: str, photo_id: str, filename: str) -> str:
    safe_name = _safe_filename(filename)
    if system_id:
        return f"sites/{site_id}/systems/{system_id}/{photo_id}/{safe_name}"
    return f"sites/{site_id}/{photo_id}/{safe_name}"


def _local_photo_path(s3_key: str) -> str:
    # Keep relative keys under the local photos directory.
    relative = s3_key.replace("\\", "/").lstrip("/")
    return os.path.join(PHOTOS_LOCAL_DIR, relative)


def _ensure_local_photo_dir(path: str) -> None:
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)


def _photo_public_url(s3_key: str, photo_id: str) -> str:
    if photos_storage_mode() == "s3":
        region = (
            os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-east-1"
        ).strip()
        return f"https://{PHOTOS_BUCKET_NAME}.s3.{region}.amazonaws.com/{s3_key}"
    return f"/api/photos/{photo_id}/content"


def _presigned_upload_url(s3_key: str, content_type: str) -> str:
    if photos_storage_mode() != "s3":
        return f"/api/photos/upload/{s3_key}"
    client = s3_client()
    return client.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": PHOTOS_BUCKET_NAME,
            "Key": s3_key,
            "ContentType": content_type,
        },
        ExpiresIn=PRESIGNED_UPLOAD_TTL_SECONDS,
    )


def _presigned_view_url(s3_key: str, photo_id: str) -> str:
    if photos_storage_mode() != "s3":
        return f"/api/photos/{photo_id}/content"
    client = s3_client()
    return client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": PHOTOS_BUCKET_NAME,
            "Key": s3_key,
        },
        ExpiresIn=PRESIGNED_VIEW_TTL_SECONDS,
    )


def normalize_photo(item: dict, *, include_view_url: bool = True) -> dict:
    photo_id = first_present(item, ("PhotoID", "photoId", "photo_id", "id"))
    site_id = first_present(item, ("SiteID", "siteId", "site_id"), default="")
    system_id = first_present(
        item, ("SystemID", "systemId", "system_id"), default=""
    )
    photo_type = first_present(
        item, ("PhotoType", "photoType", "photo_type"), default="Other"
    )
    caption = first_present(item, ("Caption", "caption"), default="")
    s3_key = first_present(item, ("S3Key", "s3Key", "s3_key", "Key"), default="")
    uploaded_at = first_present(
        item, ("UploadedAt", "uploadedAt", "uploaded_at"), default=""
    )
    uploaded_by = first_present(
        item, ("UploadedBy", "uploadedBy", "uploaded_by"), default=""
    )
    content_type = first_present(
        item, ("ContentType", "contentType", "content_type"), default=""
    )
    file_name = first_present(
        item, ("FileName", "fileName", "file_name", "Filename"), default=""
    )
    stored_url = first_present(item, ("Url", "URL", "url"), default="")
    view_url = stored_url
    if include_view_url and s3_key:
        try:
            view_url = _presigned_view_url(str(s3_key), str(photo_id or ""))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            view_url = stored_url or _photo_public_url(
                str(s3_key), str(photo_id or "")
            )
    return {
        "photoId": "" if photo_id is None else str(photo_id),
        "siteId": "" if site_id is None else str(site_id),
        "systemId": "" if system_id is None else str(system_id),
        "photoType": str(photo_type or "Other"),
        "caption": str(caption or ""),
        "s3Key": str(s3_key or ""),
        "url": str(view_url or ""),
        "uploadedAt": str(uploaded_at or ""),
        "uploadedBy": str(uploaded_by or ""),
        "contentType": str(content_type or ""),
        "fileName": str(file_name or ""),
    }


def parse_photo_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming photo create payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    site_id = _as_text(body.get("SiteID") if "SiteID" in body else body.get("siteId"))
    system_id = _as_text(
        body.get("SystemID") if "SystemID" in body else body.get("systemId")
    )
    photo_type = _as_text(
        body.get("PhotoType") if "PhotoType" in body else body.get("photoType")
    )
    caption = _as_text(body.get("Caption") if "Caption" in body else body.get("caption"))
    uploaded_by = _as_text(
        body.get("UploadedBy") if "UploadedBy" in body else body.get("uploadedBy")
    )
    content_type = _normalize_photo_content_type(
        body.get("ContentType")
        if "ContentType" in body
        else body.get("contentType")
    )
    file_name = _safe_filename(
        body.get("FileName")
        if "FileName" in body
        else body.get("fileName") or body.get("filename") or "photo.jpg"
    )

    if not site_id:
        return None, "SiteID is required"
    if len(site_id) > 64:
        return None, "SiteID must be 64 characters or fewer"
    if system_id and len(system_id) > 64:
        return None, "SystemID must be 64 characters or fewer"
    if not photo_type:
        photo_type = "Other"
    if photo_type not in PHOTO_TYPES:
        return None, "PhotoType must be one of: " + ", ".join(PHOTO_TYPES)
    if len(caption) > 500:
        return None, "Caption must be 500 characters or fewer"
    if not content_type:
        return None, "ContentType must be an image type (jpeg, png, gif, webp, heic)"

    linked_site = get_site_item(site_id)
    if linked_site is None:
        return None, f"SiteID '{site_id}' was not found in {SITES_TABLE_NAME}"

    if system_id:
        linked_system = get_system_item(system_id)
        if linked_system is None:
            return None, f"SystemID '{system_id}' was not found in {SYSTEMS_TABLE_NAME}"
        linked_site_id = str(linked_system.get("siteId") or "")
        if linked_site_id and linked_site_id != site_id:
            return None, (
                f"SystemID '{system_id}' belongs to SiteID '{linked_site_id}', "
                f"not '{site_id}'"
            )
        # Prefer the system's parent site when provided inconsistently.
        site_id = linked_site_id or site_id

    photo_id = _new_photo_id()
    s3_key = _photo_s3_key(site_id, system_id, photo_id, file_name)
    uploaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    item = {
        "PhotoID": photo_id,
        "SiteID": site_id,
        "SystemID": system_id,
        "PhotoType": photo_type,
        "Caption": caption,
        "S3Key": s3_key,
        "Url": _photo_public_url(s3_key, photo_id),
        "UploadedAt": uploaded_at,
        "UploadedBy": uploaded_by,
        "ContentType": content_type,
        "FileName": file_name,
    }
    # DynamoDB GSI keys cannot be empty strings — omit SystemID when unset.
    if not system_id:
        item.pop("SystemID", None)
    return item, None


def save_photo(item: dict) -> dict:
    """Persist photo metadata and return upload instructions."""
    ensure_photos_table()
    table = dynamodb_table(PHOTOS_TABLE_NAME)
    table.put_item(Item=item)
    content_type = str(item.get("ContentType") or "image/jpeg")
    s3_key = str(item.get("S3Key") or "")
    upload_url = _presigned_upload_url(s3_key, content_type)
    photo = normalize_photo(item)
    return {
        "ok": True,
        "table": PHOTOS_TABLE_NAME,
        "storage": photos_storage_mode(),
        "photo": photo,
        "uploadUrl": upload_url,
        "uploadHeaders": {"Content-Type": content_type},
        "uploadMethod": "PUT",
    }


def store_photo_object(
    s3_key: str, body: bytes, content_type: str | None = None
) -> dict:
    """Store image bytes in S3 or local fallback storage."""
    s3_key = _as_text(s3_key).lstrip("/")
    if not s3_key or ".." in s3_key.split("/"):
        raise ValueError("Invalid S3Key")
    payload = body or b""
    content_type = _guess_photo_content_type(content_type=content_type) or (
        _as_text(content_type) or "application/octet-stream"
    )
    if photos_storage_mode() == "s3":
        if not PHOTOS_BUCKET_NAME:
            raise RuntimeError("NOVARA_PHOTOS_BUCKET is not configured")
        s3_client().put_object(
            Bucket=PHOTOS_BUCKET_NAME,
            Key=s3_key,
            Body=payload,
            ContentType=content_type,
        )
        return {
            "ok": True,
            "storage": "s3",
            "s3Key": s3_key,
            "bytes": len(payload),
            "contentType": content_type,
        }
    return store_local_photo_bytes(s3_key, payload, content_type)


def save_photo_with_file(
    item: dict, file_bytes: bytes, *, content_type: str | None = None
) -> dict:
    """Persist metadata and immediately store the uploaded image bytes."""
    ensure_photos_table()
    s3_key = _as_text(item.get("S3Key"))
    if not s3_key:
        raise ValueError("S3Key is required")
    stored = store_photo_object(s3_key, file_bytes or b"", content_type)
    table = dynamodb_table(PHOTOS_TABLE_NAME)
    table.put_item(Item=item)
    photo = normalize_photo(item)
    return {
        "ok": True,
        "table": PHOTOS_TABLE_NAME,
        "storage": stored.get("storage") or photos_storage_mode(),
        "photo": photo,
        "uploaded": True,
        "bytes": stored.get("bytes", len(file_bytes or b"")),
    }


def list_photos(
    *,
    site_id: str | None = None,
    system_id: str | None = None,
) -> dict:
    """List photos filtered by SiteID and/or SystemID."""
    ensure_photos_table()
    table = dynamodb_table(PHOTOS_TABLE_NAME)
    site_id = _as_text(site_id)
    system_id = _as_text(system_id)

    items: list[dict] = []
    if system_id:
        query_kwargs: dict[str, Any] = {
            "IndexName": "SystemID-index",
            "KeyConditionExpression": "SystemID = :system_id",
            "ExpressionAttributeValues": {":system_id": system_id},
        }
        if site_id:
            query_kwargs["FilterExpression"] = "SiteID = :site_id"
            query_kwargs["ExpressionAttributeValues"][":site_id"] = site_id
        while True:
            response = table.query(**query_kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            query_kwargs["ExclusiveStartKey"] = last_key
    elif site_id:
        query_kwargs = {
            "IndexName": "SiteID-index",
            "KeyConditionExpression": "SiteID = :site_id",
            "ExpressionAttributeValues": {":site_id": site_id},
        }
        while True:
            response = table.query(**query_kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            query_kwargs["ExclusiveStartKey"] = last_key
    else:
        scan_kwargs: dict[str, Any] = {}
        while True:
            response = table.scan(**scan_kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            scan_kwargs["ExclusiveStartKey"] = last_key

    photos = [normalize_photo(json_safe(item)) for item in items]
    photos.sort(
        key=lambda row: (
            str(row.get("uploadedAt") or ""),
            str(row.get("photoId") or ""),
        ),
        reverse=True,
    )
    return {
        "table": PHOTOS_TABLE_NAME,
        "storage": photos_storage_mode(),
        "count": len(photos),
        "siteId": site_id,
        "systemId": system_id,
        "photos": photos,
    }


def get_photo_item(photo_id: str) -> dict | None:
    photo_id = _as_text(photo_id)
    if not photo_id:
        return None
    ensure_photos_table()
    table = dynamodb_table(PHOTOS_TABLE_NAME)
    response = table.get_item(Key={"PhotoID": photo_id})
    item = response.get("Item")
    if not item:
        return None
    return json_safe(item)


def delete_photo(photo_id: str) -> dict:
    """Delete photo metadata and best-effort remove the stored object."""
    from botocore.exceptions import ClientError

    photo_id = _as_text(photo_id)
    if not photo_id:
        raise ValueError("PhotoID is required")

    existing = get_photo_item(photo_id)
    if not existing:
        raise LookupError(f"PhotoID '{photo_id}' was not found")

    s3_key = _as_text(existing.get("S3Key"))
    table = dynamodb_table(PHOTOS_TABLE_NAME)
    try:
        table.delete_item(
            Key={"PhotoID": photo_id},
            ConditionExpression="attribute_exists(PhotoID)",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            raise LookupError(f"PhotoID '{photo_id}' was not found") from exc
        raise

    if s3_key:
        try:
            if photos_storage_mode() == "s3":
                s3_client().delete_object(Bucket=PHOTOS_BUCKET_NAME, Key=s3_key)
            else:
                local_path = _local_photo_path(s3_key)
                if os.path.isfile(local_path):
                    os.remove(local_path)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    return {
        "ok": True,
        "table": PHOTOS_TABLE_NAME,
        "deleted": True,
        "photoId": photo_id,
        "siteId": _as_text(existing.get("SiteID")),
        "systemId": _as_text(existing.get("SystemID")),
    }


def store_local_photo_bytes(s3_key: str, body: bytes, content_type: str | None = None) -> dict:
    """Write uploaded bytes to local photo storage (dev fallback)."""
    s3_key = _as_text(s3_key).lstrip("/")
    if not s3_key or ".." in s3_key.split("/"):
        raise ValueError("Invalid S3Key")
    path = _local_photo_path(s3_key)
    _ensure_local_photo_dir(path)
    with open(path, "wb") as handle:
        handle.write(body or b"")
    return {
        "ok": True,
        "storage": "local",
        "s3Key": s3_key,
        "bytes": len(body or b""),
        "contentType": _as_text(content_type),
    }


def read_photo_content(photo_id: str) -> tuple[bytes, str, str]:
    """Return (bytes, content_type, filename) for a photo object."""
    item = get_photo_item(photo_id)
    if not item:
        raise LookupError(f"PhotoID '{photo_id}' was not found")
    s3_key = _as_text(item.get("S3Key"))
    content_type = _as_text(item.get("ContentType")) or "application/octet-stream"
    file_name = _as_text(item.get("FileName")) or "photo"
    if not s3_key:
        raise LookupError(f"PhotoID '{photo_id}' has no stored object key")

    if photos_storage_mode() == "s3":
        response = s3_client().get_object(Bucket=PHOTOS_BUCKET_NAME, Key=s3_key)
        data = response["Body"].read()
        content_type = response.get("ContentType") or content_type
        return data, content_type, file_name

    path = _local_photo_path(s3_key)
    if not os.path.isfile(path):
        raise LookupError(f"Photo file for '{photo_id}' was not found")
    with open(path, "rb") as handle:
        return handle.read(), content_type, file_name


def ensure_owners_table() -> str:
    """Create NOVARAOwners if missing (pay-per-request, OwnerID hash key)."""
    global _owners_table_ready
    if _owners_table_ready:
        return OWNERS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=OWNERS_TABLE_NAME)
        _owners_table_ready = True
        return OWNERS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=OWNERS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "OwnerID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "OwnerID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=OWNERS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _owners_table_ready = True
    return OWNERS_TABLE_NAME


def normalize_owner(item: dict) -> dict:
    owner_id = first_present(item, ("OwnerID", "ownerId", "owner_id", "id"))
    name = first_present(
        item,
        ("Name", "name", "OwnerName", "ownerName"),
        default=owner_id or "Unknown owner",
    )
    address = first_present(
        item, ("Address", "address", "StreetAddress", "streetAddress"), default=""
    )
    city = first_present(item, ("City", "city"), default="")
    state = first_present(item, ("State", "state"), default="")
    zip_code = first_present(item, ("Zip", "zip", "ZipCode", "zipCode"), default="")
    contact_name = first_present(
        item, ("ContactName", "contactName", "contact_name"), default=""
    )
    contact_email = first_present(
        item, ("ContactEmail", "contactEmail", "contact_email", "Email", "email"),
        default="",
    )
    contact_phone = first_present(
        item, ("ContactPhone", "contactPhone", "contact_phone", "Phone", "phone"),
        default="",
    )
    notes = first_present(item, ("Notes", "notes"), default="")
    status = normalize_owner_status(
        first_present(item, ("Status", "status"), default="")
    )
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    location = format_location(
        {"City": city, "State": state, "Address": address}
    )
    return {
        "ownerId": "" if owner_id is None else str(owner_id),
        "name": str(name),
        "ownerName": str(name),
        "address": str(address or ""),
        "city": str(city or ""),
        "state": str(state or ""),
        "zip": str(zip_code or ""),
        "location": location,
        "contactName": str(contact_name or ""),
        "contactEmail": str(contact_email or ""),
        "contactPhone": str(contact_phone or ""),
        "notes": str(notes or ""),
        "status": status,
        "updatedAt": str(updated_at or ""),
    }


def normalize_owner_status(value, *, default: str = DEFAULT_OWNER_STATUS) -> str:
    """Return Active or Inactive; missing/unknown values use default."""
    text = _as_text(value)
    if not text:
        return default
    for status in OWNER_STATUSES:
        if text.lower() == status.lower():
            return status
    return default


def scan_owners() -> dict:
    ensure_owners_table()
    table = dynamodb_table(OWNERS_TABLE_NAME)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    owners = [normalize_owner(json_safe(item)) for item in items]
    owners.sort(
        key=lambda row: (
            (row.get("name") or "").lower(),
            (row.get("ownerId") or "").lower(),
        )
    )
    return {
        "table": OWNERS_TABLE_NAME,
        "count": len(owners),
        "owners": owners,
    }


def parse_owner_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming owner create/update payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    owner_id = _as_text(
        body.get("OwnerID") if "OwnerID" in body else body.get("ownerId")
    )
    name = _as_text(
        body.get("Name")
        if "Name" in body
        else body.get("name")
        if "name" in body
        else body.get("OwnerName")
        if "OwnerName" in body
        else body.get("ownerName")
    )
    if not owner_id:
        return None, "OwnerID is required"
    if not name:
        return None, "Name is required"
    if len(owner_id) > 64:
        return None, "OwnerID must be 64 characters or fewer"
    if len(name) > 120:
        return None, "Name must be 120 characters or fewer"

    address = _as_text(
        body.get("Address") if "Address" in body else body.get("address")
    )
    city = _as_text(body.get("City") if "City" in body else body.get("city"))
    state = _as_text(body.get("State") if "State" in body else body.get("state"))
    zip_code = _as_text(body.get("Zip") if "Zip" in body else body.get("zip"))
    contact_name = _as_text(
        body.get("ContactName") if "ContactName" in body else body.get("contactName")
    )
    contact_email = _as_text(
        body.get("ContactEmail")
        if "ContactEmail" in body
        else body.get("contactEmail")
    )
    contact_phone = _as_text(
        body.get("ContactPhone")
        if "ContactPhone" in body
        else body.get("contactPhone")
    )
    notes = _as_text(body.get("Notes") if "Notes" in body else body.get("notes"))
    raw_status = body.get("Status") if "Status" in body else body.get("status")
    if raw_status is None or _as_text(raw_status) == "":
        status = DEFAULT_OWNER_STATUS
    else:
        parsed_status = normalize_owner_status(raw_status, default="")
        if not parsed_status:
            return None, "Status must be Active or Inactive"
        status = parsed_status

    if contact_email and "@" not in contact_email:
        return None, "ContactEmail must be a valid email address"

    item = {
        "OwnerID": owner_id,
        "Name": name,
        "Address": address,
        "City": city,
        "State": state,
        "Zip": zip_code,
        "ContactName": contact_name,
        "ContactEmail": contact_email,
        "ContactPhone": contact_phone,
        "Notes": notes,
        "Status": status,
        "UpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return item, None


def save_owner(item: dict, *, mode: str = "upsert") -> dict:
    """Write an owner to DynamoDB. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    ensure_owners_table()
    table = dynamodb_table(OWNERS_TABLE_NAME)
    kwargs = {"Item": item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(OwnerID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(OwnerID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(f"OwnerID '{item['OwnerID']}' already exists") from exc
            if mode == "update":
                raise LookupError(f"OwnerID '{item['OwnerID']}' was not found") from exc
        raise

    return {
        "ok": True,
        "table": OWNERS_TABLE_NAME,
        "owner": normalize_owner(item),
    }


def owner_has_linked_sites(owner_id: str) -> bool:
    """True when one or more NOVARASites rows still reference this OwnerID."""
    target = _as_text(owner_id)
    if not target:
        return False
    sites = scan_sites(include_system_counts=False).get("sites") or []
    return any(site_belongs_to_owner(site, target) for site in sites)


def delete_owner(owner_id: str) -> dict:
    """Permanently delete an owner when no sites still reference OwnerID."""
    from botocore.exceptions import ClientError

    owner_id = _as_text(owner_id)
    if not owner_id:
        raise ValueError("OwnerID is required")

    ensure_owners_table()
    table = dynamodb_table(OWNERS_TABLE_NAME)
    existing = table.get_item(Key={"OwnerID": owner_id}).get("Item")
    if not existing:
        raise LookupError(f"OwnerID '{owner_id}' was not found")

    if owner_has_linked_sites(owner_id):
        raise ValueError(OWNER_LINKED_SITES_ERROR)

    try:
        table.delete_item(
            Key={"OwnerID": owner_id},
            ConditionExpression="attribute_exists(OwnerID)",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            raise LookupError(f"OwnerID '{owner_id}' was not found") from exc
        raise

    return {
        "ok": True,
        "table": OWNERS_TABLE_NAME,
        "deleted": True,
        "ownerId": owner_id,
    }


def ensure_mgmt_companies_table() -> str:
    """Create NOVARAMgmtCompanies if missing (pay-per-request, MgmtCompanyID hash key)."""
    global _mgmt_companies_table_ready
    if _mgmt_companies_table_ready:
        return MGMT_COMPANIES_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=MGMT_COMPANIES_TABLE_NAME)
        _mgmt_companies_table_ready = True
        return MGMT_COMPANIES_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=MGMT_COMPANIES_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "MgmtCompanyID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "MgmtCompanyID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=MGMT_COMPANIES_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _mgmt_companies_table_ready = True
    return MGMT_COMPANIES_TABLE_NAME


def normalize_mgmt_company(item: dict) -> dict:
    company_id = first_present(
        item, ("MgmtCompanyID", "mgmtCompanyId", "mgmt_company_id", "id")
    )
    name = first_present(
        item,
        ("Name", "name", "MgmtCompanyName", "mgmtCompanyName"),
        default=company_id or "Unknown management company",
    )
    address = first_present(
        item, ("Address", "address", "StreetAddress", "streetAddress"), default=""
    )
    city = first_present(item, ("City", "city"), default="")
    state = first_present(item, ("State", "state"), default="")
    zip_code = first_present(item, ("Zip", "zip", "ZipCode", "zipCode"), default="")
    contact_name = first_present(
        item, ("ContactName", "contactName", "contact_name"), default=""
    )
    contact_email = first_present(
        item,
        ("ContactEmail", "contactEmail", "contact_email", "Email", "email"),
        default="",
    )
    contact_phone = first_present(
        item,
        ("ContactPhone", "contactPhone", "contact_phone", "Phone", "phone"),
        default="",
    )
    notes = first_present(item, ("Notes", "notes"), default="")
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    location = format_location(
        {"City": city, "State": state, "Address": address}
    )
    return {
        "mgmtCompanyId": "" if company_id is None else str(company_id),
        "name": str(name),
        "mgmtCompanyName": str(name),
        "address": str(address or ""),
        "city": str(city or ""),
        "state": str(state or ""),
        "zip": str(zip_code or ""),
        "location": location,
        "contactName": str(contact_name or ""),
        "contactEmail": str(contact_email or ""),
        "contactPhone": str(contact_phone or ""),
        "notes": str(notes or ""),
        "updatedAt": str(updated_at or ""),
    }


def management_company_codes(ids):
    """Persist short public IDs separately from immutable relationship keys."""
    import re
    from botocore.exceptions import ClientError

    ensure_settings_table()
    table = dynamodb_table(SETTINGS_TABLE_NAME)
    key = {"SettingKey": "MANAGEMENT-COMPANY-ID-REGISTRY"}
    for attempt in range(8):
        old = table.get_item(Key=key, ConsistentRead=True).get("Item") or {}
        codes = dict(old.get("Codes") or {})
        original = dict(codes)
        used = set(codes.values())
        # Reserve real MGT IDs first, including existing records and new creates.
        for identity in sorted(set(ids)):
            if re.fullmatch(r"MGT[0-9]+", identity):
                if identity not in codes and identity in used:
                    raise ValueError(f"MgmtCompanyID '{identity}' already exists")
                codes[identity] = identity
                used.add(identity)
        number = max([int(code[3:]) for code in used] or [0])
        for identity in sorted(set(ids)):
            if identity not in codes:
                number += 1
                codes[identity] = f"MGT{number:03d}"
        if codes == original:
            return codes
        revision = int(old.get("Revision", 0))
        kwargs = dict(Item={**key, "Codes": codes, "Revision": revision + 1})
        if old:
            kwargs.update(ConditionExpression="#r = :r", ExpressionAttributeNames={"#r": "Revision"}, ExpressionAttributeValues={":r": revision})
        else:
            kwargs["ConditionExpression"] = "attribute_not_exists(SettingKey)"
        try:
            table.put_item(**kwargs)
            return codes
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
    raise RuntimeError("Management company IDs are busy; please retry")


def scan_mgmt_companies() -> dict:
    ensure_mgmt_companies_table()
    table = dynamodb_table(MGMT_COMPANIES_TABLE_NAME)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    companies = [normalize_mgmt_company(json_safe(item)) for item in items]
    codes = management_company_codes([row["mgmtCompanyId"] for row in companies])
    for row in companies:
        row["mgmtCompanyCode"] = codes[row["mgmtCompanyId"]]
    companies.sort(
        key=lambda row: (
            (row.get("name") or "").lower(),
            (row.get("mgmtCompanyId") or "").lower(),
        )
    )
    return {
        "table": MGMT_COMPANIES_TABLE_NAME,
        "count": len(companies),
        "mgmtCompanies": companies,
        "nextMgmtCompanyId": f"MGT{max([int(code[3:]) for code in codes.values()] or [0]) + 1:03d}",
    }


def parse_mgmt_company_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming management company create/update payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    company_id = _as_text(
        body.get("MgmtCompanyID")
        if "MgmtCompanyID" in body
        else body.get("mgmtCompanyId")
    )
    name = _as_text(
        body.get("Name")
        if "Name" in body
        else body.get("name")
        if "name" in body
        else body.get("MgmtCompanyName")
        if "MgmtCompanyName" in body
        else body.get("mgmtCompanyName")
    )
    if not company_id:
        return None, "MgmtCompanyID is required"
    if not name:
        return None, "Name is required"
    if len(company_id) > 64:
        return None, "MgmtCompanyID must be 64 characters or fewer"
    if len(name) > 120:
        return None, "Name must be 120 characters or fewer"

    address = _as_text(
        body.get("Address") if "Address" in body else body.get("address")
    )
    city = _as_text(body.get("City") if "City" in body else body.get("city"))
    state = _as_text(body.get("State") if "State" in body else body.get("state"))
    zip_code = _as_text(body.get("Zip") if "Zip" in body else body.get("zip"))
    contact_name = _as_text(
        body.get("ContactName") if "ContactName" in body else body.get("contactName")
    )
    contact_email = _as_text(
        body.get("ContactEmail")
        if "ContactEmail" in body
        else body.get("contactEmail")
    )
    contact_phone = _as_text(
        body.get("ContactPhone")
        if "ContactPhone" in body
        else body.get("contactPhone")
    )
    notes = _as_text(body.get("Notes") if "Notes" in body else body.get("notes"))

    if contact_email and "@" not in contact_email:
        return None, "ContactEmail must be a valid email address"

    item = {
        "MgmtCompanyID": company_id,
        "Name": name,
        "Address": address,
        "City": city,
        "State": state,
        "Zip": zip_code,
        "ContactName": contact_name,
        "ContactEmail": contact_email,
        "ContactPhone": contact_phone,
        "Notes": notes,
        "UpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return item, None


def save_mgmt_company(item: dict, *, mode: str = "upsert") -> dict:
    """Write a management company to DynamoDB. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    ensure_mgmt_companies_table()
    table = dynamodb_table(MGMT_COMPANIES_TABLE_NAME)
    # Register existing IDs before reserving a new sequential public ID.
    scan_mgmt_companies()
    management_company_codes([item["MgmtCompanyID"]])
    kwargs = {"Item": item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(MgmtCompanyID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(MgmtCompanyID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(
                    f"MgmtCompanyID '{item['MgmtCompanyID']}' already exists"
                ) from exc
            if mode == "update":
                raise LookupError(
                    f"MgmtCompanyID '{item['MgmtCompanyID']}' was not found"
                ) from exc
        raise

    return {
        "ok": True,
        "table": MGMT_COMPANIES_TABLE_NAME,
        "mgmtCompany": normalize_mgmt_company(item),
    }


def handle_mgmt_company_delete_request(company_id, *, headers=None):
    """Delete an unlinked management company; never cascade to customer records."""
    from botocore.exceptions import ClientError
    user, error = optional_auth_user(headers)
    if error or not user:
        return 401, {"error": error or "Sign in to delete a management company."}
    if user.get("role") != "aem":
        return 403, {"error": "An AEM administrator must delete management companies."}
    try:
        ensure_mgmt_companies_table()
        table = dynamodb_table(MGMT_COMPANIES_TABLE_NAME)
        existing = table.get_item(Key={"MgmtCompanyID": company_id}, ConsistentRead=True).get("Item")
        if not existing:
            return 404, {"error": "Management company was not found."}
        name = str(existing.get("Name") or existing.get("MgmtCompanyName") or "").strip().casefold()
        for table_name, label in [(SITES_TABLE_NAME, "sites"),
                                  (os.environ.get("NOVARA_COMPANIES_TABLE", "NOVARACompanies"), "company records"),
                                  (os.environ.get("NOVARA_CONTACTS_TABLE", "NOVARAContacts"), "contacts"),
                                  (LEADS_TABLE_NAME, "leads"), (USERS_TABLE_NAME, "users")]:
            linked_table = dynamodb_table(table_name)
            kwargs = {"ConsistentRead": True}
            while True:
                response = linked_table.scan(**kwargs)
                for row in response.get("Items", []):
                    id_match = any(str(row.get(key) or "") == company_id for key in ("MgmtCompanyID", "mgmtCompanyId", "ManagementCompanyID"))
                    name_match = bool(name) and any(str(row.get(key) or "").strip().casefold() == name for key in ("MgmtCompany", "MgmtCompanyName", "ManagementCompany", "mgmtCompany"))
                    if id_match or name_match:
                        return 409, {"error": f"This company has linked {label}. Reassign or remove those links before deleting the company."}
                if not response.get("LastEvaluatedKey"):
                    break
                kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        # Keep the public ID reserved even after deletion.
        scan_mgmt_companies()
        table.delete_item(Key={"MgmtCompanyID": company_id}, ConditionExpression="attribute_exists(MgmtCompanyID)")
        return 200, {"ok": True, "deleted": True, "mgmtCompanyId": company_id}
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return 404, {"error": "Management company was not found."}
        return 500, {"error": "Unable to delete company; no linked records were removed."}


def ensure_leads_table() -> str:
    """Create NOVARALeads if missing (pay-per-request, LeadID hash key)."""
    global _leads_table_ready
    if _leads_table_ready:
        return LEADS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=LEADS_TABLE_NAME)
        _leads_table_ready = True
        return LEADS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=LEADS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "LeadID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "LeadID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=LEADS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _leads_table_ready = True
    return LEADS_TABLE_NAME


def normalize_lead(item: dict) -> dict:
    lead_id = first_present(item, ("LeadID", "leadId", "lead_id", "id"))
    company_name = first_present(
        item,
        (
            "CompanyName",
            "companyName",
            "SiteName",
            "siteName",
            "Name",
            "name",
        ),
        default=lead_id or "Unknown lead",
    )
    contact_name = first_present(
        item, ("ContactName", "contactName", "contact_name"), default=""
    )
    contact_email = first_present(
        item,
        ("ContactEmail", "contactEmail", "contact_email", "Email", "email"),
        default="",
    )
    contact_phone = first_present(
        item,
        ("ContactPhone", "contactPhone", "contact_phone", "Phone", "phone"),
        default="",
    )
    source = first_present(item, ("Source", "source"), default="")
    system_type = first_present(
        item, ("SystemType", "systemType", "system_type"), default=""
    )
    # Legacy lead value "DHW" was renamed to "DHW NG".
    if str(system_type or "").strip() == "DHW":
        system_type = "DHW NG"
    stage = first_present(item, ("Stage", "stage"), default="")
    next_follow_up = first_present(
        item,
        ("NextFollowUp", "nextFollowUp", "next_follow_up", "NextFollowup"),
        default="",
    )
    assigned_to = first_present(
        item, ("AssignedTo", "assignedTo", "assigned_to"), default=""
    )
    estimated_savings = first_present(
        item,
        ("EstimatedSavings", "estimatedSavings", "estimated_savings"),
        default=None,
    )
    if estimated_savings is not None and estimated_savings != "":
        estimated_savings = json_safe(estimated_savings)
    else:
        estimated_savings = None
    notes = first_present(item, ("Notes", "notes"), default="")
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    return {
        "leadId": "" if lead_id is None else str(lead_id),
        "companyName": str(company_name),
        "siteName": str(company_name),
        "contactName": str(contact_name or ""),
        "contactEmail": str(contact_email or ""),
        "contactPhone": str(contact_phone or ""),
        "source": str(source or ""),
        "systemType": str(system_type or ""),
        "siteType": str(first_present(item, ("SiteType", "siteType"), default="") or ""),
        "stage": str(stage or ""),
        "nextFollowUp": str(next_follow_up or ""),
        "assignedTo": str(assigned_to or ""),
        "estimatedSavings": estimated_savings,
        "notes": str(notes or ""),
        "updatedAt": str(updated_at or ""),
    }


def scan_leads() -> dict:
    ensure_leads_table()
    table = dynamodb_table(LEADS_TABLE_NAME)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    leads = [normalize_lead(json_safe(item)) for item in items]
    leads.sort(
        key=lambda row: (
            (row.get("nextFollowUp") or "9999-99-99"),
            (row.get("companyName") or "").lower(),
            (row.get("leadId") or "").lower(),
        )
    )
    return {
        "table": LEADS_TABLE_NAME,
        "count": len(leads),
        "leads": leads,
    }


LEAD_SITE_TYPES = ["Private School","Hotel","Multifamily","Country Club","Nonprofit / YMCA / Recreation Center","Swimming School","Other"]


def parse_lead_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming lead create/update payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    lead_id = _as_text(
        body.get("LeadID") if "LeadID" in body else body.get("leadId")
    )
    company_name = _as_text(
        body.get("CompanyName")
        if "CompanyName" in body
        else body.get("companyName")
        if "companyName" in body
        else body.get("SiteName")
        if "SiteName" in body
        else body.get("siteName")
        if "siteName" in body
        else body.get("Name")
        if "Name" in body
        else body.get("name")
    )
    if not lead_id:
        return None, "LeadID is required"
    if not company_name:
        return None, "CompanyName is required"
    if len(lead_id) > 64:
        return None, "LeadID must be 64 characters or fewer"
    if len(company_name) > 160:
        return None, "CompanyName must be 160 characters or fewer"

    contact_name = _as_text(
        body.get("ContactName") if "ContactName" in body else body.get("contactName")
    )
    contact_email = _as_text(
        body.get("ContactEmail")
        if "ContactEmail" in body
        else body.get("contactEmail")
    )
    contact_phone = _as_text(
        body.get("ContactPhone")
        if "ContactPhone" in body
        else body.get("contactPhone")
    )
    site_type = _as_text(body.get("SiteType") if "SiteType" in body else body.get("siteType"))
    if site_type and site_type not in LEAD_SITE_TYPES:
        return None, "SiteType must be one of: " + ", ".join(LEAD_SITE_TYPES)
    source = _as_text(body.get("Source") if "Source" in body else body.get("source"))
    system_type = _as_text(
        body.get("SystemType") if "SystemType" in body else body.get("systemType")
    )
    # Legacy lead value "DHW" was renamed to "DHW NG".
    if system_type == "DHW":
        system_type = "DHW NG"
    stage = _as_text(body.get("Stage") if "Stage" in body else body.get("stage"))
    next_follow_up = _as_text(
        body.get("NextFollowUp")
        if "NextFollowUp" in body
        else body.get("nextFollowUp")
    )
    assigned_to = _as_text(
        body.get("AssignedTo") if "AssignedTo" in body else body.get("assignedTo")
    )
    notes = _as_text(body.get("Notes") if "Notes" in body else body.get("notes"))

    if contact_email and "@" not in contact_email:
        return None, "ContactEmail must be a valid email address"
    if source and source not in LEAD_SOURCES:
        return None, "Source must be one of: " + ", ".join(LEAD_SOURCES)
    if system_type and system_type not in LEAD_SYSTEM_TYPES:
        return None, "SystemType must be one of: " + ", ".join(LEAD_SYSTEM_TYPES)
    if stage and stage not in LEAD_STAGES:
        return None, "Stage must be one of: " + ", ".join(LEAD_STAGES)
    if next_follow_up:
        try:
            datetime.strptime(next_follow_up, "%Y-%m-%d")
        except ValueError:
            return None, "NextFollowUp must be a date in YYYY-MM-DD format"

    estimated_raw = (
        body.get("EstimatedSavings")
        if "EstimatedSavings" in body
        else body.get("estimatedSavings")
    )
    estimated_savings = None
    if estimated_raw is not None and estimated_raw != "":
        try:
            estimated_savings = Decimal(str(estimated_raw).strip())
        except (TypeError, ValueError, ArithmeticError):
            return None, "EstimatedSavings must be a number"
        if estimated_savings < 0:
            return None, "EstimatedSavings must be zero or greater"

    item = {
        "LeadID": lead_id,
        "CompanyName": company_name,
        "ContactName": contact_name,
        "ContactEmail": contact_email,
        "ContactPhone": contact_phone,
        "Source": source,
        "SystemType": system_type,
        "Stage": stage or "New Lead",
        "NextFollowUp": next_follow_up,
        "AssignedTo": assigned_to,
        "Notes": notes,
        "UpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if "SiteType" in body or "siteType" in body:
        item["SiteType"] = site_type
    if estimated_savings is not None:
        item["EstimatedSavings"] = estimated_savings
    else:
        item["EstimatedSavings"] = None
    return item, None


def save_lead(item: dict, *, mode: str = "upsert") -> dict:
    """Write a lead to DynamoDB. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    ensure_leads_table()
    table = dynamodb_table(LEADS_TABLE_NAME)
    # Preserve classification when older clients omit the optional field.
    if mode != "create" and "SiteType" not in item:
        existing = table.get_item(Key={"LeadID": item["LeadID"]}).get("Item") or {}
        if "SiteType" in existing:
            item = dict(item, SiteType=existing["SiteType"])
    # DynamoDB rejects Python None / float; omit empty optional numeric.
    write_item = {k: v for k, v in item.items() if v is not None}
    kwargs = {"Item": write_item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(LeadID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(LeadID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(f"LeadID '{item['LeadID']}' already exists") from exc
            if mode == "update":
                raise LookupError(f"LeadID '{item['LeadID']}' was not found") from exc
        raise

    return {
        "ok": True,
        "table": LEADS_TABLE_NAME,
        "lead": normalize_lead(write_item),
    }


def ensure_settings_table() -> str:
    """Create NOVARASettings if missing (pay-per-request, SettingKey hash)."""
    global _settings_table_ready
    if _settings_table_ready:
        return SETTINGS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=SETTINGS_TABLE_NAME)
        _settings_table_ready = True
        return SETTINGS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=SETTINGS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "SettingKey", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "SettingKey", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=SETTINGS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _settings_table_ready = True
    return SETTINGS_TABLE_NAME


def mask_secret(value: str | None) -> str:
    """Return a display-safe mask; never echo the full secret."""
    text = _as_text(value)
    if not text:
        return ""
    if len(text) <= 4:
        return "••••"
    return "••••" + text[-4:]


def looks_like_masked_secret(value: str | None) -> bool:
    text = _as_text(value)
    if not text:
        return False
    return text.startswith("•") or text.startswith("*")


def _default_utilityapi_settings() -> dict:
    return {
        "apiKeyConfigured": False,
        "apiKeyMasked": "",
        "baseUrl": DEFAULT_UTILITYAPI_BASE_URL,
        "accountId": "",
        "authorizationId": "",
        "updatedAt": "",
    }


def normalize_utilityapi_settings(item: dict | None) -> dict:
    """Public settings shape — API key is never included in full."""
    data = _default_utilityapi_settings()
    if not isinstance(item, dict):
        return data
    api_key = first_present(item, ("ApiKey", "apiKey", "Token", "token"), default="")
    api_key_text = _as_text(api_key)
    base_url = first_present(
        item, ("BaseUrl", "baseUrl", "base_url"), default=DEFAULT_UTILITYAPI_BASE_URL
    )
    account_id = first_present(
        item, ("AccountId", "accountId", "account_id"), default=""
    )
    authorization_id = first_present(
        item,
        (
            "AuthorizationId",
            "authorizationId",
            "authorization_id",
            "AuthorizationIDs",
            "authorizationIds",
        ),
        default="",
    )
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    data["apiKeyConfigured"] = bool(api_key_text)
    data["apiKeyMasked"] = mask_secret(api_key_text)
    data["baseUrl"] = _as_text(base_url) or DEFAULT_UTILITYAPI_BASE_URL
    data["accountId"] = _as_text(account_id)
    data["authorizationId"] = _as_text(authorization_id)
    data["updatedAt"] = _as_text(updated_at)
    return data


def get_utilityapi_settings_item() -> dict | None:
    ensure_settings_table()
    table = dynamodb_table(SETTINGS_TABLE_NAME)
    response = table.get_item(Key={"SettingKey": UTILITYAPI_SETTING_KEY})
    item = response.get("Item")
    return json_safe(item) if item else None


def get_utilityapi_settings() -> dict:
    item = get_utilityapi_settings_item()
    return {
        "ok": True,
        "table": SETTINGS_TABLE_NAME,
        "settings": normalize_utilityapi_settings(item),
    }


def get_utilityapi_api_key() -> str:
    """Internal helper for a future live UtilityAPI client. Not exposed over HTTP."""
    item = get_utilityapi_settings_item() or {}
    return _as_text(
        first_present(item, ("ApiKey", "apiKey", "Token", "token"), default="")
    )


def parse_utilityapi_settings_payload(
    body: dict | None, existing: dict | None = None
) -> tuple[dict | None, str | None]:
    """Validate UtilityAPI settings. Blank/masked apiKey keeps the stored secret."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    existing = existing if isinstance(existing, dict) else {}
    existing_key = _as_text(
        first_present(existing, ("ApiKey", "apiKey", "Token", "token"), default="")
    )

    submitted_key = _as_text(
        body.get("ApiKey")
        if "ApiKey" in body
        else body.get("apiKey")
        if "apiKey" in body
        else body.get("Token")
        if "Token" in body
        else body.get("token")
    )
    clear_flag = body.get("ClearApiKey")
    if clear_flag is None:
        clear_flag = body.get("clearApiKey")
    clear_api_key = bool(clear_flag) and str(clear_flag).strip().lower() not in (
        "0",
        "false",
        "no",
    )

    if clear_api_key:
        api_key = ""
    elif not submitted_key or looks_like_masked_secret(submitted_key):
        api_key = existing_key
    else:
        if len(submitted_key) > 256:
            return None, "ApiKey must be 256 characters or fewer"
        api_key = submitted_key

    base_url = _as_text(
        body.get("BaseUrl") if "BaseUrl" in body else body.get("baseUrl")
    )
    if not base_url:
        base_url = _as_text(
            first_present(
                existing,
                ("BaseUrl", "baseUrl", "base_url"),
                default=DEFAULT_UTILITYAPI_BASE_URL,
            )
        ) or DEFAULT_UTILITYAPI_BASE_URL
    if len(base_url) > 300:
        return None, "BaseUrl must be 300 characters or fewer"
    if base_url and not (
        base_url.startswith("https://") or base_url.startswith("http://")
    ):
        return None, "BaseUrl must start with https:// or http://"

    account_id = _as_text(
        body.get("AccountId") if "AccountId" in body else body.get("accountId")
    )
    if "AccountId" not in body and "accountId" not in body:
        account_id = _as_text(
            first_present(existing, ("AccountId", "accountId", "account_id"), default="")
        )
    if len(account_id) > 120:
        return None, "AccountId must be 120 characters or fewer"

    authorization_id = _as_text(
        body.get("AuthorizationId")
        if "AuthorizationId" in body
        else body.get("authorizationId")
        if "authorizationId" in body
        else body.get("AuthorizationIDs")
        if "AuthorizationIDs" in body
        else body.get("authorizationIds")
    )
    if (
        "AuthorizationId" not in body
        and "authorizationId" not in body
        and "AuthorizationIDs" not in body
        and "authorizationIds" not in body
    ):
        authorization_id = _as_text(
            first_present(
                existing,
                (
                    "AuthorizationId",
                    "authorizationId",
                    "authorization_id",
                    "AuthorizationIDs",
                    "authorizationIds",
                ),
                default="",
            )
        )
    if len(authorization_id) > 500:
        return None, "AuthorizationId must be 500 characters or fewer"

    item = {
        "SettingKey": UTILITYAPI_SETTING_KEY,
        "ApiKey": api_key,
        "BaseUrl": base_url,
        "AccountId": account_id,
        "AuthorizationId": authorization_id,
        "UpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return item, None


def save_utilityapi_settings(item: dict) -> dict:
    ensure_settings_table()
    table = dynamodb_table(SETTINGS_TABLE_NAME)
    write_item = {k: v for k, v in item.items() if v is not None}
    table.put_item(Item=write_item)
    return {
        "ok": True,
        "table": SETTINGS_TABLE_NAME,
        "settings": normalize_utilityapi_settings(write_item),
    }


def ensure_utility_bills_table() -> str:
    """Create NOVARAUtilityBills if missing (pay-per-request, RecordID hash)."""
    global _utility_bills_table_ready
    if _utility_bills_table_ready:
        return UTILITY_BILLS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=UTILITY_BILLS_TABLE_NAME)
        _utility_bills_table_ready = True
        return UTILITY_BILLS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=UTILITY_BILLS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "RecordID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "RecordID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=UTILITY_BILLS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _utility_bills_table_ready = True
    return UTILITY_BILLS_TABLE_NAME


def _scan_utility_bill_items() -> list[dict]:
    ensure_utility_bills_table()
    table = dynamodb_table(UTILITY_BILLS_TABLE_NAME)
    items: list[dict] = []
    scan_kwargs: dict = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return items


def next_utility_bill_id(existing_items: list[dict] | None = None) -> str:
    items = existing_items if existing_items is not None else _scan_utility_bill_items()
    max_num = 0
    for item in items:
        record_id = first_present(
            item, ("RecordID", "recordId", "record_id", "id")
        )
        if not record_id:
            continue
        match = _BILL_ID_PATTERN.match(str(record_id).strip())
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"BILL{max_num + 1:03d}"


def _serialize_raw_data(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(json_safe(value), separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)


def _parse_raw_data(value):
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return json_safe(value)
    text = str(value).strip()
    if not text:
        return None
    if text[:1] in "{[":
        try:
            return json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return text
    return text


def normalize_utility_bill(item: dict) -> dict:
    record_id = first_present(
        item, ("RecordID", "recordId", "record_id", "id")
    )
    site_id = first_present(item, ("SiteID", "siteId", "site_id"), default="")
    utility_account_id = first_present(
        item,
        (
            "UtilityAccountID",
            "utilityAccountId",
            "utility_account_id",
            "AccountNumber",
            "accountNumber",
        ),
        default="",
    )
    authorization_id = first_present(
        item,
        ("AuthorizationID", "AuthorizationId", "authorizationId", "authorization_id"),
        default="",
    )
    period_start = first_present(
        item,
        ("PeriodStart", "periodStart", "period_start", "BillStart", "billStart"),
        default="",
    )
    period_end = first_present(
        item,
        ("PeriodEnd", "periodEnd", "period_end", "BillEnd", "billEnd"),
        default="",
    )
    usage_amount = first_present(
        item, ("UsageAmount", "usageAmount", "usage_amount", "Usage"), default=None
    )
    if usage_amount is not None and usage_amount != "":
        usage_amount = json_safe(usage_amount)
    else:
        usage_amount = None
    usage_unit = first_present(
        item, ("UsageUnit", "usageUnit", "usage_unit", "Unit"), default=""
    )
    cost = first_present(
        item, ("Cost", "cost", "AmountBilled", "amountBilled"), default=None
    )
    if cost is not None and cost != "":
        cost = json_safe(cost)
    else:
        cost = None
    currency = first_present(item, ("Currency", "currency"), default="USD")
    raw_data = _parse_raw_data(
        first_present(item, ("RawData", "rawData", "raw_data", "Summary"), default="")
    )
    last_synced = first_present(
        item,
        ("LastSyncedAt", "lastSyncedAt", "last_synced_at", "SyncedAt"),
        default="",
    )
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    return {
        "recordId": "" if record_id is None else str(record_id),
        "siteId": str(site_id or ""),
        "utilityAccountId": str(utility_account_id or ""),
        "authorizationId": str(authorization_id or ""),
        "periodStart": str(period_start or ""),
        "periodEnd": str(period_end or ""),
        "usageAmount": usage_amount,
        "usageUnit": str(usage_unit or ""),
        "cost": cost,
        "currency": str(currency or "USD") or "USD",
        "rawData": raw_data,
        "lastSyncedAt": str(last_synced or ""),
        "updatedAt": str(updated_at or ""),
    }


def scan_utility_bills(*, site_id: str | None = None) -> dict:
    site_filter = _as_text(site_id)
    items = _scan_utility_bill_items()
    bills = [normalize_utility_bill(json_safe(item)) for item in items]
    if site_filter:
        bills = [
            row
            for row in bills
            if str(row.get("siteId") or "").strip().upper() == site_filter.upper()
        ]
    bills.sort(
        key=lambda row: (
            str(row.get("periodEnd") or ""),
            str(row.get("recordId") or ""),
        ),
        reverse=True,
    )
    return {
        "table": UTILITY_BILLS_TABLE_NAME,
        "count": len(bills),
        "siteId": site_filter or None,
        "bills": bills,
    }


def parse_utility_bill_payload(
    body: dict | None, *, require_record_id: bool = False
) -> tuple[dict | None, str | None]:
    """Validate a utility bill / usage record for storage (no live UtilityAPI call)."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    record_id = _as_text(
        body.get("RecordID") if "RecordID" in body else body.get("recordId")
    )
    if require_record_id and not record_id:
        return None, "RecordID is required"
    if record_id and len(record_id) > 64:
        return None, "RecordID must be 64 characters or fewer"

    site_id = _as_text(body.get("SiteID") if "SiteID" in body else body.get("siteId"))
    if not site_id:
        return None, "SiteID is required"
    if len(site_id) > 64:
        return None, "SiteID must be 64 characters or fewer"

    utility_account_id = _as_text(
        body.get("UtilityAccountID")
        if "UtilityAccountID" in body
        else body.get("utilityAccountId")
        if "utilityAccountId" in body
        else body.get("AccountNumber")
        if "AccountNumber" in body
        else body.get("accountNumber")
    )
    if len(utility_account_id) > 120:
        return None, "UtilityAccountID must be 120 characters or fewer"

    authorization_id = _as_text(
        body.get("AuthorizationID")
        if "AuthorizationID" in body
        else body.get("AuthorizationId")
        if "AuthorizationId" in body
        else body.get("authorizationId")
    )
    if len(authorization_id) > 120:
        return None, "AuthorizationID must be 120 characters or fewer"

    period_start = _as_text(
        body.get("PeriodStart")
        if "PeriodStart" in body
        else body.get("periodStart")
        if "periodStart" in body
        else body.get("BillStart")
        if "BillStart" in body
        else body.get("billStart")
    )
    period_end = _as_text(
        body.get("PeriodEnd")
        if "PeriodEnd" in body
        else body.get("periodEnd")
        if "periodEnd" in body
        else body.get("BillEnd")
        if "BillEnd" in body
        else body.get("billEnd")
    )
    for label, value in (("PeriodStart", period_start), ("PeriodEnd", period_end)):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                return None, f"{label} must be a date in YYYY-MM-DD format"

    usage_raw = (
        body.get("UsageAmount")
        if "UsageAmount" in body
        else body.get("usageAmount")
        if "usageAmount" in body
        else body.get("Usage")
    )
    usage_amount = None
    if usage_raw is not None and usage_raw != "":
        try:
            usage_amount = Decimal(str(usage_raw).strip())
        except (TypeError, ValueError, ArithmeticError):
            return None, "UsageAmount must be a number"

    usage_unit = _as_text(
        body.get("UsageUnit")
        if "UsageUnit" in body
        else body.get("usageUnit")
        if "usageUnit" in body
        else body.get("Unit")
    )
    if usage_unit and len(usage_unit) > 32:
        return None, "UsageUnit must be 32 characters or fewer"

    cost_raw = (
        body.get("Cost")
        if "Cost" in body
        else body.get("cost")
        if "cost" in body
        else body.get("AmountBilled")
        if "AmountBilled" in body
        else body.get("amountBilled")
    )
    cost = None
    if cost_raw is not None and cost_raw != "":
        try:
            cost = Decimal(str(cost_raw).strip())
        except (TypeError, ValueError, ArithmeticError):
            return None, "Cost must be a number"

    currency = _as_text(
        body.get("Currency") if "Currency" in body else body.get("currency")
    ) or "USD"
    if len(currency) > 8:
        return None, "Currency must be 8 characters or fewer"

    raw_source = (
        body.get("RawData")
        if "RawData" in body
        else body.get("rawData")
        if "rawData" in body
        else body.get("Summary")
    )
    raw_data = _serialize_raw_data(raw_source)
    if len(raw_data) > 350_000:
        return None, "RawData is too large to store"

    last_synced = _as_text(
        body.get("LastSyncedAt")
        if "LastSyncedAt" in body
        else body.get("lastSyncedAt")
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not last_synced:
        last_synced = now

    item = {
        "RecordID": record_id,
        "SiteID": site_id,
        "UtilityAccountID": utility_account_id,
        "AuthorizationID": authorization_id,
        "PeriodStart": period_start,
        "PeriodEnd": period_end,
        "UsageUnit": usage_unit,
        "Currency": currency,
        "RawData": raw_data,
        "LastSyncedAt": last_synced,
        "UpdatedAt": now,
    }
    if usage_amount is not None:
        item["UsageAmount"] = usage_amount
    if cost is not None:
        item["Cost"] = cost
    return item, None


def save_utility_bill(item: dict, *, mode: str = "upsert") -> dict:
    """Write a utility bill record. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    ensure_utility_bills_table()
    write_item = {k: v for k, v in item.items() if v is not None}
    record_id = _as_text(write_item.get("RecordID"))
    if not record_id:
        if mode == "update":
            raise ValueError("RecordID is required")
        record_id = next_utility_bill_id()
        write_item["RecordID"] = record_id

    table = dynamodb_table(UTILITY_BILLS_TABLE_NAME)
    kwargs = {"Item": write_item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(RecordID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(RecordID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(f"RecordID '{record_id}' already exists") from exc
            if mode == "update":
                raise LookupError(f"RecordID '{record_id}' was not found") from exc
        raise

    return {
        "ok": True,
        "table": UTILITY_BILLS_TABLE_NAME,
        "bill": normalize_utility_bill(write_item),
    }


def ensure_users_table() -> str:
    """Create NOVARAUsers if missing (pay-per-request, UserID hash key)."""
    global _users_table_ready
    if _users_table_ready:
        return USERS_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    try:
        client.describe_table(TableName=USERS_TABLE_NAME)
        _users_table_ready = True
        return USERS_TABLE_NAME
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise

    try:
        client.create_table(
            TableName=USERS_TABLE_NAME,
            AttributeDefinitions=[
                {"AttributeName": "UserID", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "UserID", "KeyType": "HASH"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceInUseException":
            raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=USERS_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _users_table_ready = True
    return USERS_TABLE_NAME


def ensure_preapproved_table() -> str:
    """Create NOVARAPreapprovedEmails if missing (pay-per-request, Email hash key)."""
    global _preapproved_table_ready
    if _preapproved_table_ready:
        return PREAPPROVED_TABLE_NAME

    from botocore.exceptions import ClientError

    client = dynamodb_resource().meta.client
    created = False
    try:
        client.describe_table(TableName=PREAPPROVED_TABLE_NAME)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code != "ResourceNotFoundException":
            raise
        try:
            client.create_table(
                TableName=PREAPPROVED_TABLE_NAME,
                AttributeDefinitions=[
                    {"AttributeName": "Email", "AttributeType": "S"},
                ],
                KeySchema=[
                    {"AttributeName": "Email", "KeyType": "HASH"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
            created = True
        except ClientError as create_exc:
            create_code = (create_exc.response.get("Error") or {}).get("Code")
            if create_code != "ResourceInUseException":
                raise

    waiter = client.get_waiter("table_exists")
    waiter.wait(
        TableName=PREAPPROVED_TABLE_NAME,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )
    _preapproved_table_ready = True
    if created:
        _seed_preapproved_emails(force=True)
    else:
        _seed_preapproved_emails(force=False)
    return PREAPPROVED_TABLE_NAME


def _seed_preapproved_emails(*, force: bool = False) -> None:
    """Seed default/env pre-approved emails once (marker prevents re-seed)."""
    table = dynamodb_table(PREAPPROVED_TABLE_NAME)
    if not force:
        marker = table.get_item(Key={"Email": _PREAPPROVED_SEED_MARKER}).get("Item")
        if marker:
            return
        # If real emails already exist, just write the marker.
        existing = list_preapproved_emails(include_ensure=False)
        if existing:
            table.put_item(
                Item={
                    "Email": _PREAPPROVED_SEED_MARKER,
                    "IsMeta": True,
                    "SeededAt": datetime.now(timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                }
            )
            return

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for email in sorted(_env_preapproved_emails()):
        table.put_item(
            Item={
                "Email": email,
                "CreatedAt": now,
                "Source": "seed",
            }
        )
    table.put_item(
        Item={
            "Email": _PREAPPROVED_SEED_MARKER,
            "IsMeta": True,
            "SeededAt": now,
        }
    )


def list_preapproved_emails(*, include_ensure: bool = True) -> list[str]:
    if include_ensure:
        ensure_preapproved_table()
    table = dynamodb_table(PREAPPROVED_TABLE_NAME)
    emails: list[str] = []
    scan_kwargs: dict[str, Any] = {}
    while True:
        response = table.scan(**scan_kwargs)
        for item in response.get("Items", []):
            email = str(item.get("Email") or "").strip().lower()
            if not email or email == _PREAPPROVED_SEED_MARKER:
                continue
            if item.get("IsMeta"):
                continue
            emails.append(email)
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    emails.sort()
    return emails


def is_email_preapproved(email: str) -> bool:
    target = (email or "").strip().lower()
    if not target:
        return False
    # Prefer DynamoDB list; fall back to env snapshot if table unavailable.
    try:
        ensure_preapproved_table()
        table = dynamodb_table(PREAPPROVED_TABLE_NAME)
        item = table.get_item(Key={"Email": target}).get("Item")
        if item and not item.get("IsMeta"):
            return True
        return False
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return target in PREAPPROVED_EMAILS


def add_preapproved_email(email: str) -> dict:
    target = (email or "").strip().lower()
    if not target or not _EMAIL_PATTERN.match(target):
        raise ValueError("Email must be a valid email address")
    if target == _PREAPPROVED_SEED_MARKER:
        raise ValueError("Email is reserved")
    ensure_preapproved_table()
    table = dynamodb_table(PREAPPROVED_TABLE_NAME)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    table.put_item(
        Item={
            "Email": target,
            "CreatedAt": now,
            "Source": "admin",
        }
    )
    return {
        "ok": True,
        "table": PREAPPROVED_TABLE_NAME,
        "email": target,
        "preapprovedEmails": list_preapproved_emails(),
        "message": f"Pre-approved email '{target}' added.",
    }


def remove_preapproved_email(email: str) -> dict:
    target = (email or "").strip().lower()
    if not target:
        raise ValueError("Email is required")
    if target == _PREAPPROVED_SEED_MARKER:
        raise ValueError("Email is reserved")
    ensure_preapproved_table()
    table = dynamodb_table(PREAPPROVED_TABLE_NAME)
    existing = table.get_item(Key={"Email": target}).get("Item")
    if not existing or existing.get("IsMeta"):
        raise LookupError(f"Pre-approved email '{target}' was not found")
    table.delete_item(Key={"Email": target})
    return {
        "ok": True,
        "table": PREAPPROVED_TABLE_NAME,
        "email": target,
        "preapprovedEmails": list_preapproved_emails(),
        "message": f"Pre-approved email '{target}' removed.",
    }


def _role_label(role: str) -> str:
    key = str(role or "").strip().lower()
    return USER_ROLE_LABELS.get(key, key or "—")


def _app_url(path: str, query: dict[str, str] | None = None) -> str:
    clean = path if str(path).startswith("/") else f"/{path}"
    if query:
        clean = f"{clean}?{urlencode(query)}"
    if APP_BASE_URL:
        return f"{APP_BASE_URL}{clean}"
    return clean


def send_novara_email(
    *,
    to_address: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
) -> dict:
    """Send email via SES. Never raises — signup/approval must not fail on mail."""
    to_addr = (to_address or "").strip()
    if not to_addr:
        return {"ok": False, "skipped": True, "reason": "missing recipient"}
    from_addr = SES_FROM_EMAIL
    if not from_addr:
        _LOGGER.warning("NOVARA email skipped (no from address): %s", subject)
        return {"ok": False, "skipped": True, "reason": "missing from address"}

    # Local/dev escape hatch: log instead of calling SES.
    if (os.environ.get("NOVARA_EMAIL_MODE") or "").strip().lower() == "log":
        _LOGGER.info(
            "NOVARA email (log mode) to=%s subject=%s\n%s",
            to_addr,
            subject,
            text_body,
        )
        return {"ok": True, "mode": "log", "to": to_addr, "subject": subject}

    try:
        import boto3

        client = boto3.client("ses", **_aws_client_kwargs())
        body: dict[str, Any] = {"Text": {"Data": text_body, "Charset": "UTF-8"}}
        if html_body:
            body["Html"] = {"Data": html_body, "Charset": "UTF-8"}
        response = client.send_email(
            Source=from_addr,
            Destination={"ToAddresses": [to_addr]},
            Message={
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": body,
            },
        )
        return {
            "ok": True,
            "mode": "ses",
            "to": to_addr,
            "subject": subject,
            "messageId": response.get("MessageId"),
        }
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        _LOGGER.warning("NOVARA email failed to=%s subject=%s: %s", to_addr, subject, exc)
        return {
            "ok": False,
            "mode": "ses",
            "to": to_addr,
            "subject": subject,
            "error": str(exc),
        }


def _aws_client_kwargs() -> dict[str, str]:
    kwargs: dict[str, str] = {}
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if region:
        kwargs["region_name"] = region
    return kwargs


def _format_signup_date(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return "—"
    return text.replace("T", " ").replace("Z", " UTC")[:19]


def build_welcome_email(user: dict) -> tuple[str, str, str]:
    name = str(user.get("fullName") or "there").strip() or "there"
    role = _role_label(str(user.get("role") or ""))
    login_url = _app_url("login.html", {"role": str(user.get("role") or "aem")})
    subject = "Welcome to NOVARA — your account is active"
    text = (
        f"Hi {name},\n\n"
        "Congratulations — your NOVARA account is active. You can sign in now.\n\n"
        f"Role: {role}\n"
        f"Sign in: {login_url}\n\n"
        "— The NOVARA / AEM team\n"
    )
    safe_name = html.escape(name)
    safe_role = html.escape(role)
    safe_login = html.escape(login_url)
    html_body = (
        f"<p>Hi {safe_name},</p>"
        "<p>Congratulations — your <strong>NOVARA</strong> account is active. "
        "You can sign in now.</p>"
        f"<p><strong>Role:</strong> {safe_role}</p>"
        f'<p><a href="{safe_login}">Sign in to NOVARA</a></p>'
        "<p>— The NOVARA / AEM team</p>"
    )
    return subject, text, html_body


def build_admin_alert_email(user: dict, *, decision_token: str) -> tuple[str, str, str]:
    name = str(user.get("fullName") or "—")
    email = str(user.get("email") or "—")
    role = _role_label(str(user.get("role") or ""))
    company = str(user.get("company") or "—") or "—"
    signup_date = _format_signup_date(str(user.get("createdAt") or ""))
    user_id = str(user.get("userId") or "")
    approve_url = _app_url(
        "account-decision.html",
        {
            "userId": user_id,
            "token": decision_token,
            "decision": "approve",
        },
    )
    reject_url = _app_url(
        "account-decision.html",
        {
            "userId": user_id,
            "token": decision_token,
            "decision": "reject",
        },
    )
    users_url = _app_url("users.html", {"focus": user_id})
    subject = f"NOVARA account pending approval: {name}"
    text = (
        "A new NOVARA user signed up and needs approval.\n\n"
        f"Name: {name}\n"
        f"Email: {email}\n"
        f"Role: {role}\n"
        f"Company: {company}\n"
        f"Sign-up date: {signup_date}\n"
        f"User ID: {user_id}\n\n"
        f"Approve: {approve_url}\n"
        f"Reject: {reject_url}\n"
        f"Users admin: {users_url}\n"
    )
    html_body = (
        "<p>A new <strong>NOVARA</strong> user signed up and needs approval.</p>"
        "<table cellpadding='6' cellspacing='0' style='border-collapse:collapse'>"
        f"<tr><td><strong>Name</strong></td><td>{html.escape(name)}</td></tr>"
        f"<tr><td><strong>Email</strong></td><td>{html.escape(email)}</td></tr>"
        f"<tr><td><strong>Role</strong></td><td>{html.escape(role)}</td></tr>"
        f"<tr><td><strong>Company</strong></td><td>{html.escape(company)}</td></tr>"
        f"<tr><td><strong>Sign-up date</strong></td><td>{html.escape(signup_date)}</td></tr>"
        f"<tr><td><strong>User ID</strong></td><td>{html.escape(user_id)}</td></tr>"
        "</table>"
        "<p style='margin-top:20px'>"
        f'<a href="{html.escape(approve_url)}" '
        'style="background:#0f6b4c;color:#fff;padding:10px 16px;'
        'text-decoration:none;border-radius:6px;margin-right:10px">'
        "Approve</a>"
        f'<a href="{html.escape(reject_url)}" '
        'style="background:#b42318;color:#fff;padding:10px 16px;'
        'text-decoration:none;border-radius:6px">'
        "Reject</a>"
        "</p>"
        f'<p><a href="{html.escape(users_url)}">Open Users admin</a></p>'
    )
    return subject, text, html_body


def build_rejection_email(user: dict, reason: str) -> tuple[str, str, str]:
    name = str(user.get("fullName") or "there").strip() or "there"
    reason_text = str(reason or "").strip() or "No reason was provided."
    subject = "Update on your NOVARA account request"
    text = (
        f"Hi {name},\n\n"
        "Thank you for your interest in NOVARA. After review, we are unable to "
        "activate your account at this time.\n\n"
        f"Reason: {reason_text}\n\n"
        "If you believe this is a mistake or have questions, reply to this email "
        f"or contact {ADMIN_ALERT_EMAIL}.\n\n"
        "— The NOVARA / AEM team\n"
    )
    html_body = (
        f"<p>Hi {html.escape(name)},</p>"
        "<p>Thank you for your interest in <strong>NOVARA</strong>. After review, "
        "we are unable to activate your account at this time.</p>"
        f"<p><strong>Reason:</strong> {html.escape(reason_text)}</p>"
        "<p>If you believe this is a mistake or have questions, reply to this email "
        f"or contact {html.escape(ADMIN_ALERT_EMAIL)}.</p>"
        "<p>— The NOVARA / AEM team</p>"
    )
    return subject, text, html_body


def notify_user_welcome(user: dict) -> dict:
    subject, text, html_body = build_welcome_email(user)
    return send_novara_email(
        to_address=str(user.get("email") or ""),
        subject=subject,
        text_body=text,
        html_body=html_body,
    )


def notify_admin_pending_signup(user: dict, *, decision_token: str) -> dict:
    subject, text, html_body = build_admin_alert_email(
        user, decision_token=decision_token
    )
    return send_novara_email(
        to_address=ADMIN_ALERT_EMAIL,
        subject=subject,
        text_body=text,
        html_body=html_body,
    )


def notify_user_rejection(user: dict, reason: str) -> dict:
    subject, text, html_body = build_rejection_email(user, reason)
    return send_novara_email(
        to_address=str(user.get("email") or ""),
        subject=subject,
        text_body=text,
        html_body=html_body,
    )


def hash_password(password: str) -> str:
    """Store passwords as pbkdf2_sha256$iterations$salt$hash (stdlib only)."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PASSWORD_HASH_ITERATIONS,
    )
    return (
        f"pbkdf2_sha256${PASSWORD_HASH_ITERATIONS}${salt}${digest.hex()}"
    )


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    try:
        algo, iterations_s, salt, hash_hex = str(stored).split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iterations_s)
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        )
        return secrets.compare_digest(digest.hex(), hash_hex)
    except (TypeError, ValueError):
        return False


def normalize_user(item: dict, *, include_sensitive: bool = False) -> dict:
    user_id = first_present(item, ("UserID", "userId", "user_id", "id"))
    full_name = first_present(
        item, ("FullName", "fullName", "full_name", "Name", "name"), default=""
    )
    email = first_present(item, ("Email", "email"), default="")
    role = first_present(item, ("Role", "role"), default="")
    company = first_present(
        item,
        ("Company", "company", "Organization", "organization", "Org", "org"),
        default="",
    )
    status = first_present(item, ("Status", "status"), default="Pending")
    created_at = first_present(
        item, ("CreatedAt", "createdAt", "created_at"), default=""
    )
    updated_at = first_present(
        item, ("UpdatedAt", "updatedAt", "updated_at"), default=""
    )
    rejection_reason = first_present(
        item,
        ("RejectionReason", "rejectionReason", "rejection_reason"),
        default="",
    )
    owner_id = first_present(item, ("OwnerID", "ownerId", "owner_id"), default="")
    role_text = str(role or "").lower().strip()
    status_text = str(status or "Pending").strip()
    if status_text.lower() == "approved":
        status_text = "Active"
    payload = {
        "userId": "" if user_id is None else str(user_id),
        "fullName": str(full_name or ""),
        "email": str(email or "").strip().lower(),
        "role": role_text,
        "company": str(company or ""),
        "ownerId": str(owner_id or ""),
        "status": status_text,
        "rejectionReason": str(rejection_reason or ""),
        "createdAt": str(created_at or ""),
        "updatedAt": str(updated_at or ""),
    }
    if include_sensitive:
        payload["passwordHash"] = str(
            first_present(
                item, ("PasswordHash", "passwordHash", "password_hash"), default=""
            )
            or ""
        )
        payload["decisionTokenHash"] = str(
            first_present(
                item,
                ("DecisionTokenHash", "decisionTokenHash", "decision_token_hash"),
                default="",
            )
            or ""
        )
    return payload


def persist_user_owner_id(user_id: str, owner_id: str) -> None:
    """Store a resolved OwnerID on the NOVARAUsers row."""
    target_id = _as_text(user_id)
    owner = _as_text(owner_id)
    if not target_id or not owner:
        return
    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    table.update_item(
        Key={"UserID": target_id},
        UpdateExpression="SET OwnerID = :oid, UpdatedAt = :updated",
        ExpressionAttributeValues={":oid": owner, ":updated": now_s},
        ConditionExpression="attribute_exists(UserID)",
    )


def find_owner_matching_user(user: dict | None) -> dict | None:
    """Match a user to a NOVARAOwners row by OwnerID, contact email, or company name."""
    if not isinstance(user, dict):
        return None
    stored_id = _as_text(user.get("ownerId") or user.get("OwnerID") or "")
    email = _as_text(user.get("email") or user.get("Email") or "").lower()
    company = _as_text(user.get("company") or user.get("Company") or "").lower()
    try:
        owners = list((scan_owners().get("owners") or []))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        owners = []

    if stored_id:
        for owner in owners:
            if _as_text(owner.get("ownerId")) == stored_id:
                return owner
        return {"ownerId": stored_id}

    email_match = None
    company_match = None
    for owner in owners:
        contact = _as_text(owner.get("contactEmail") or "").lower()
        name = _as_text(owner.get("name") or owner.get("ownerName") or "").lower()
        if email and contact and contact == email:
            email_match = owner
            break
        if company and name and name == company and company_match is None:
            company_match = owner
    return email_match or company_match


def enrich_user_owner_id(user: dict | None, *, persist: bool = False) -> dict:
    """Ensure an Owner-role (or already-linked) user has ownerId populated."""
    if not isinstance(user, dict):
        return {}
    enriched = dict(user)
    stored = _as_text(enriched.get("ownerId") or enriched.get("OwnerID") or "")
    role = str(enriched.get("role") or "").lower().strip()
    if stored:
        enriched["ownerId"] = stored
        return enriched
    if role != "owner":
        enriched["ownerId"] = ""
        return enriched
    match = find_owner_matching_user(enriched)
    owner_id = _as_text((match or {}).get("ownerId") or "")
    enriched["ownerId"] = owner_id
    if persist and owner_id and enriched.get("userId"):
        try:
            persist_user_owner_id(str(enriched["userId"]), owner_id)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return enriched


def owner_scope_id(user: dict | None) -> str | None:
    """OwnerID to scope site queries, or None when the user may see all sites.

    Returns an empty string when the user is an Owner but no OwnerID is linked
    (callers should treat that as an empty result set).
    """
    if not user:
        return None
    role = str(user.get("role") or "").lower().strip()
    if role == "aem":
        return None
    if role == "owner":
        return _as_text(user.get("ownerId") or "")
    linked = _as_text(user.get("ownerId") or "")
    if linked:
        return linked
    return None


def site_belongs_to_owner(site: dict | None, owner_id: str) -> bool:
    target = _as_text(owner_id)
    if not target or not isinstance(site, dict):
        return False
    site_owner_id = _as_text(site.get("ownerId") or "")
    site_owner = _as_text(site.get("owner") or "")
    return site_owner_id == target or site_owner == target


def filter_sites_by_owner_id(payload: dict, owner_id: str) -> dict:
    sites = list(payload.get("sites") or [])
    if owner_id:
        sites = [site for site in sites if site_belongs_to_owner(site, owner_id)]
    else:
        sites = []
    filtered = dict(payload)
    filtered["sites"] = sites
    filtered["count"] = len(sites)
    filtered["scopedOwnerId"] = owner_id
    return filtered


def filter_systems_by_owner_id(payload: dict, owner_id: str) -> dict:
    allowed_ids: set[str] = set()
    if owner_id:
        try:
            sites = scan_sites(include_system_counts=False).get("sites") or []
            allowed_ids = {
                str(site.get("siteId"))
                for site in sites
                if site.get("siteId") and site_belongs_to_owner(site, owner_id)
            }
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    systems = [
        row
        for row in (payload.get("systems") or [])
        if str(row.get("siteId") or "") in allowed_ids
    ]
    filtered = dict(payload)
    filtered["systems"] = systems
    filtered["count"] = len(systems)
    filtered["scopedOwnerId"] = owner_id
    return filtered


def optional_auth_user(
    headers: dict | None,
) -> tuple[dict | None, str | None]:
    """Return (user, error). error is set when a bearer token was sent but invalid."""
    token = _bearer_token_from_headers(headers)
    if not token:
        return None, None
    try:
        return resolve_session_token(token), None
    except PermissionError as exc:
        return None, str(exc)


def _scan_user_items() -> list[dict]:
    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    items: list[dict] = []
    scan_kwargs: dict[str, Any] = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key
    return items


def next_user_id(existing_items: list[dict] | None = None) -> str:
    items = existing_items if existing_items is not None else _scan_user_items()
    max_num = 0
    for item in items:
        user_id = first_present(item, ("UserID", "userId", "user_id", "id"))
        if not user_id:
            continue
        match = _USER_ID_PATTERN.match(str(user_id).strip())
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"USR{max_num + 1:03d}"


def find_user_by_email(email: str) -> dict | None:
    target = (email or "").strip().lower()
    if not target:
        return None
    for item in _scan_user_items():
        item_email = first_present(item, ("Email", "email"), default="")
        if str(item_email or "").strip().lower() == target:
            return json_safe(item)
    return None


def find_user_by_id(user_id: str) -> dict | None:
    target = _as_text(user_id)
    if not target:
        return None
    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    response = table.get_item(Key={"UserID": target})
    item = response.get("Item")
    return json_safe(item) if item else None


def scan_users(*, status: str | None = None) -> dict:
    status_filter = _as_text(status) if status else ""
    if status_filter and status_filter not in USER_STATUSES:
        raise ValueError(
            "status must be one of: " + ", ".join(USER_STATUSES)
        )
    items = _scan_user_items()
    users = [normalize_user(json_safe(item)) for item in items
             if str(item.get("Status") or item.get("status") or "") != "Deleted"]
    if status_filter:
        users = [row for row in users if row.get("status") == status_filter]
    users.sort(
        key=lambda row: (
            0 if row.get("status") == "Pending" else 1,
            (row.get("createdAt") or ""),
            (row.get("fullName") or "").lower(),
            (row.get("userId") or "").lower(),
        )
    )
    try:
        preapproved = list_preapproved_emails()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        preapproved = sorted(PREAPPROVED_EMAILS)
    return {
        "table": USERS_TABLE_NAME,
        "count": len(users),
        "users": users,
        "preapprovedEmails": preapproved,
        "adminAlertEmail": ADMIN_ALERT_EMAIL,
    }


def parse_signup_payload(body: dict | None) -> tuple[dict | None, str | None]:
    if not isinstance(body, dict):
        return None, "JSON body is required"

    full_name = _as_text(
        body.get("FullName")
        if "FullName" in body
        else body.get("fullName")
        if "fullName" in body
        else body.get("Name")
        if "Name" in body
        else body.get("name")
    )
    email = _as_text(
        body.get("Email") if "Email" in body else body.get("email")
    ).lower()
    password = body.get("Password") if "Password" in body else body.get("password")
    password_text = "" if password is None else str(password)
    role = _as_text(
        body.get("Role") if "Role" in body else body.get("role")
    ).lower()
    company = _as_text(
        body.get("Company")
        if "Company" in body
        else body.get("company")
        if "company" in body
        else body.get("Organization")
        if "Organization" in body
        else body.get("organization")
    )

    if not full_name:
        return None, "FullName is required"
    if len(full_name) > 120:
        return None, "FullName must be 120 characters or fewer"
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        return None, "Email must be a valid email address"
    if len(email) > 160:
        return None, "Email must be 160 characters or fewer"
    if len(password_text) < 8:
        return None, "Password must be at least 8 characters"
    if len(password_text) > 128:
        return None, "Password must be 128 characters or fewer"
    if role not in USER_ROLES:
        return None, "Role must be one of: " + ", ".join(USER_ROLES)
    if company and len(company) > 160:
        return None, "Company must be 160 characters or fewer"

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Status is finalized in create_user_from_signup after the pre-approved check.
    item = {
        "FullName": full_name,
        "Email": email,
        "PasswordHash": hash_password(password_text),
        "Role": role,
        "Company": company,
        "Status": "Pending",
        "CreatedAt": now,
        "UpdatedAt": now,
    }
    return item, None


def create_user_from_signup(item: dict) -> dict:
    from botocore.exceptions import ClientError

    existing = find_user_by_email(item["Email"])
    if existing:
        raise ValueError(f"Email '{item['Email']}' is already registered")

    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    preapproved = is_email_preapproved(item["Email"])
    status = "Active" if preapproved else "Pending"
    decision_token = ""
    # Allocate IDs with a few retries in case of concurrent sign-ups.
    last_error: Exception | None = None
    for _ in range(5):
        user_id = next_user_id()
        write_item = dict(item)
        write_item["UserID"] = user_id
        write_item["Status"] = status
        if status == "Pending":
            decision_token = secrets.token_urlsafe(32)
            write_item["DecisionTokenHash"] = _hash_session_token(decision_token)
        try:
            table.put_item(
                Item=write_item,
                ConditionExpression="attribute_not_exists(UserID)",
            )
            user = normalize_user(write_item)
            email_result: dict | None = None
            if user["status"] == "Active":
                email_result = notify_user_welcome(user)
                message = "Account created and activated (pre-approved email)."
            else:
                email_result = notify_admin_pending_signup(
                    user, decision_token=decision_token
                )
                message = "Account created and pending admin approval."
            result = {
                "ok": True,
                "table": USERS_TABLE_NAME,
                "user": user,
                "message": message,
            }
            if email_result is not None:
                result["email"] = {
                    "ok": bool(email_result.get("ok")),
                    "mode": email_result.get("mode"),
                    "skipped": bool(email_result.get("skipped")),
                }
            return result
        except ClientError as exc:
            code = (exc.response.get("Error") or {}).get("Code")
            if code == "ConditionalCheckFailedException":
                last_error = ValueError(f"UserID '{user_id}' already exists")
                continue
            raise
    if last_error:
        raise last_error
    raise RuntimeError("Failed to allocate a UserID")


def _hash_session_token(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def create_session_for_user(user_id: str) -> dict:
    """Issue a bearer session token and persist its hash on the user row."""
    target_id = _as_text(user_id)
    if not target_id:
        raise ValueError("UserID is required")

    token_secret = secrets.token_urlsafe(32)
    token = f"{target_id}.{token_secret}"
    token_hash = _hash_session_token(token)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=max(60, SESSION_TTL_SECONDS))
    now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_s = expires.strftime("%Y-%m-%dT%H:%M:%SZ")

    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    table.update_item(
        Key={"UserID": target_id},
        UpdateExpression=(
            "SET SessionTokenHash = :hash, SessionExpiresAt = :expires, "
            "UpdatedAt = :updated"
        ),
        ExpressionAttributeValues={
            ":hash": token_hash,
            ":expires": expires_s,
            ":updated": now_s,
        },
        ConditionExpression="attribute_exists(UserID)",
    )
    return {"token": token, "expiresAt": expires_s}


def clear_session_for_user(user_id: str) -> None:
    target_id = _as_text(user_id)
    if not target_id:
        return
    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    table.update_item(
        Key={"UserID": target_id},
        UpdateExpression=(
            "REMOVE SessionTokenHash, SessionExpiresAt SET UpdatedAt = :updated"
        ),
        ExpressionAttributeValues={":updated": now_s},
        ConditionExpression="attribute_exists(UserID)",
    )


def resolve_session_token(token: str) -> dict:
    """Validate a bearer token and return the Active user it belongs to."""
    raw = _as_text(token)
    if not raw or "." not in raw:
        raise PermissionError("Invalid or expired session")

    user_id, _sep, _secret = raw.partition(".")
    if not user_id or not _secret:
        raise PermissionError("Invalid or expired session")

    item = find_user_by_id(user_id)
    if not item:
        raise PermissionError("Invalid or expired session")

    stored_hash = first_present(
        item, ("SessionTokenHash", "sessionTokenHash", "session_token_hash"), default=""
    )
    if not stored_hash or not secrets.compare_digest(
        str(stored_hash), _hash_session_token(raw)
    ):
        raise PermissionError("Invalid or expired session")

    expires_raw = first_present(
        item, ("SessionExpiresAt", "sessionExpiresAt", "session_expires_at"), default=""
    )
    expires_text = str(expires_raw or "").strip()
    if not expires_text:
        raise PermissionError("Invalid or expired session")
    try:
        expires_at = datetime.strptime(expires_text, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError as exc:
        raise PermissionError("Invalid or expired session") from exc
    if datetime.now(timezone.utc) >= expires_at:
        raise PermissionError("Invalid or expired session")

    user = enrich_user_owner_id(normalize_user(item), persist=True)
    if (user.get("status") or "Pending") != "Active":
        raise PermissionError("Your account is not active.")
    return user


def authenticate_user(email: str, password: str) -> dict:
    item = find_user_by_email(email)
    # Use a generic failure for missing users / bad passwords.
    if not item or not verify_password(password, item.get("PasswordHash") or ""):
        raise PermissionError("Invalid email or password")

    user = enrich_user_owner_id(normalize_user(item), persist=True)
    status = user.get("status") or "Pending"
    if status == "Pending":
        raise PermissionError(
            "Your account is pending approval. An AEM admin must activate it before you can sign in."
        )
    if status == "Rejected":
        raise PermissionError(
            "Your account request was rejected. Contact an AEM admin for help."
        )
    if status != "Active":
        raise PermissionError("Your account is not active.")

    session = create_session_for_user(user["userId"])
    return {
        "ok": True,
        "table": USERS_TABLE_NAME,
        "user": user,
        "token": session["token"],
        "expiresAt": session["expiresAt"],
        "message": "Signed in successfully.",
    }


def update_user_status(
    user_id: str,
    status: str,
    *,
    rejection_reason: str | None = None,
    send_rejection_email: bool = True,
    decision_token: str | None = None,
) -> dict:
    from botocore.exceptions import ClientError

    target_id = _as_text(user_id)
    next_status = _as_text(status)
    if not target_id:
        raise ValueError("UserID is required")
    if next_status not in ("Active", "Rejected", "OnHold"):
        raise ValueError("Status must be Active, Rejected or OnHold")

    existing = find_user_by_id(target_id)
    if not existing:
        raise LookupError(f"UserID '{target_id}' was not found")

    if decision_token:
        if next_status not in ("Active", "Rejected"):
            raise PermissionError("Email decision links cannot suspend accounts")
        stored_hash = first_present(
            existing,
            ("DecisionTokenHash", "decisionTokenHash", "decision_token_hash"),
            default="",
        )
        if not stored_hash or not secrets.compare_digest(
            str(stored_hash), _hash_session_token(str(decision_token))
        ):
            raise PermissionError("Invalid or expired decision token")
        current_status = str(
            first_present(existing, ("Status", "status"), default="Pending") or "Pending"
        )
        if current_status != "Pending":
            raise ValueError("Only Pending accounts can be decided via email link")

    reason_text = _as_text(rejection_reason)
    if next_status == "Rejected" and not reason_text:
        raise ValueError("RejectionReason is required when rejecting a user")
    if reason_text and len(reason_text) > 500:
        raise ValueError("RejectionReason must be 500 characters or fewer")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ensure_users_table()
    table = dynamodb_table(USERS_TABLE_NAME)

    update_expression = "SET #status = :status, UpdatedAt = :updated"
    names = {"#status": "Status"}
    values: dict[str, Any] = {":status": next_status, ":updated": now}
    remove_parts: list[str] = ["DecisionTokenHash"]
    if next_status != "Active":
        remove_parts.extend(["SessionTokenHash", "SessionExpiresAt"])

    if next_status == "Rejected":
        update_expression += ", RejectionReason = :reason"
        values[":reason"] = reason_text
    else:
        remove_parts.append("RejectionReason")

    if remove_parts:
        update_expression += " REMOVE " + ", ".join(remove_parts)

    try:
        response = table.update_item(
            Key={"UserID": target_id},
            UpdateExpression=update_expression,
            ConditionExpression="attribute_exists(UserID)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            raise LookupError(f"UserID '{target_id}' was not found") from exc
        raise

    updated = json_safe(response.get("Attributes") or existing)
    updated["Status"] = next_status
    updated["UpdatedAt"] = now
    if next_status == "Rejected":
        updated["RejectionReason"] = reason_text
    else:
        updated.pop("RejectionReason", None)
    user = normalize_user(updated)

    email_result: dict | None = None
    if next_status == "Active" and normalize_user(existing).get("status") == "Pending":
        email_result = notify_user_welcome(user)
    elif next_status == "Rejected" and send_rejection_email:
        email_result = notify_user_rejection(user, reason_text)

    result = {
        "ok": True,
        "table": USERS_TABLE_NAME,
        "user": user,
        "message": f"User status set to {next_status}.",
    }
    if email_result is not None:
        result["email"] = {
            "ok": bool(email_result.get("ok")),
            "mode": email_result.get("mode"),
            "skipped": bool(email_result.get("skipped")),
        }
    return result


def _sync_site_from_systems(site_id: str) -> None:
    """Update NOVARASites.Systems (+ Status when derivable) from live NOVARASystems."""
    if not site_id:
        return
    summary = summarize_systems_by_site().get(str(site_id), {"count": 0, "statuses": []})
    count = int(summary.get("count") or 0)
    derived_status = derive_site_status_from_systems(summary.get("statuses") or [])

    table = dynamodb_table(SITES_TABLE_NAME)
    update_expression = "SET #systems = :count"
    names = {"#systems": "Systems"}
    values: dict[str, Any] = {":count": count}
    if derived_status:
        update_expression += ", #status = :status"
        names["#status"] = "Status"
        values[":status"] = derived_status

    table.update_item(
        Key={"SiteID": site_id},
        UpdateExpression=update_expression,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
        ConditionExpression="attribute_exists(SiteID)",
    )


# Back-compat alias used by older call sites / tests.
_sync_site_systems_count = _sync_site_from_systems


def format_location(item: dict) -> str:
    city = first_present(item, ("City", "city"))
    state = first_present(item, ("State", "state"))
    if city and state:
        return f"{city}, {state}"
    if city:
        return str(city)
    if state:
        return str(state)
    location = first_present(
        item,
        ("Location", "location", "Address", "address", "StreetAddress", "streetAddress"),
    )
    return str(location) if location is not None else "—"


def normalize_site(item: dict) -> dict:
    site_id = first_present(item, ("SiteID", "siteId", "site_id", "id", "PK"))
    name = first_present(
        item,
        ("SiteName", "siteName", "Name", "name", "site", "Site"),
        default=site_id or "Unknown site",
    )
    address = first_present(
        item,
        ("Address", "address", "StreetAddress", "streetAddress"),
        default="",
    )
    systems_raw = first_present(
        item,
        (
            "Systems",
            "systems",
            "SystemCount",
            "systemCount",
            "NumSystems",
            "numSystems",
        ),
    )
    systems = systems_count(systems_raw)
    if systems is None:
        systems = 0
    status = first_present(
        item,
        ("Status", "status", "SiteStatus", "siteStatus"),
        default="Online",
    )
    system_type = normalize_system_type(
        first_present(item, ("SystemType", "systemType", "system_type"), default="")
    )
    owner = str(first_present(item, ("Owner", "owner"), default="") or "")
    owner_id = first_present(item, ("OwnerID", "ownerId"), default="")
    owner_id = str(owner_id or owner or "")
    return {
        "siteId": "" if site_id is None else str(site_id),
        "name": str(name),
        "siteName": str(name),
        "owner": owner,
        "ownerId": owner_id,
        "mgmtCompany": str(
            first_present(item, ("MgmtCompany", "mgmtCompany", "mgmt_company"), default="")
            or ""
        ),
        "address": str(address or ""),
        "city": str(first_present(item, ("City", "city"), default="") or ""),
        "state": str(first_present(item, ("State", "state"), default="") or ""),
        "zip": str(first_present(item, ("Zip", "zip", "ZIP"), default="") or ""),
        "systemType": system_type,
        "status": str(status),
        "systems": systems,
        "location": format_location(item),
    }


def scan_sites(*, include_system_counts: bool = True) -> dict:
    table = dynamodb_table(SITES_TABLE_NAME)
    items = []
    scan_kwargs = {}
    while True:
        response = table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    sites = [normalize_site(json_safe(item)) for item in items]
    if include_system_counts:
        try:
            summary = summarize_systems_by_site()
            for site in sites:
                site_id = site.get("siteId") or ""
                info = summary.get(site_id) or {"count": 0, "statuses": []}
                site["systems"] = int(info.get("count") or 0)
                derived = derive_site_status_from_systems(info.get("statuses") or [])
                if derived:
                    site["status"] = derived
                elif site["systems"] == 0 and not site.get("status"):
                    site["status"] = "Online"
        except Exception:  # noqa: BLE001
            # Keep stored Systems/Status values if NOVARASystems is unavailable.
            traceback.print_exc()
    sites.sort(key=lambda site: (site.get("name") or "").lower())
    return {
        "table": SITES_TABLE_NAME,
        "count": len(sites),
        "sites": sites,
    }


def get_site_item(site_id: str) -> dict | None:
    table = dynamodb_table(SITES_TABLE_NAME)
    response = table.get_item(Key={"SiteID": site_id})
    item = response.get("Item")
    if not item:
        return None
    return normalize_site(json_safe(item))


def _as_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_site_payload(body: dict | None) -> tuple[dict | None, str | None]:
    """Validate and normalize an incoming site create/update payload."""
    if not isinstance(body, dict):
        return None, "JSON body is required"

    site_id = _as_text(body.get("SiteID") if "SiteID" in body else body.get("siteId"))
    site_name = _as_text(
        body.get("SiteName") if "SiteName" in body else body.get("siteName")
    )
    if not site_id:
        return None, "SiteID is required"
    if not site_name:
        return None, "SiteName is required"
    if len(site_id) > 64:
        return None, "SiteID must be 64 characters or fewer"

    system_type = _as_text(
        body.get("SystemType") if "SystemType" in body else body.get("systemType")
    )
    if system_type:
        system_type = normalize_system_type(system_type)
        if system_type not in SYSTEM_TYPES:
            return None, "SystemType must be one of: " + ", ".join(SYSTEM_TYPES)

    status = _as_text(body.get("Status") if "Status" in body else body.get("status"))
    if status and status not in SITE_STATUSES:
        return None, "Status must be one of: " + ", ".join(SITE_STATUSES)

    systems_raw = body.get("Systems") if "Systems" in body else body.get("systems")
    systems = 0
    if systems_raw is not None and systems_raw != "":
        try:
            systems = int(systems_raw)
        except (TypeError, ValueError):
            return None, "Systems must be a number"
        if systems < 0:
            return None, "Systems must be zero or greater"

    owner = _as_text(body.get("Owner") if "Owner" in body else body.get("owner"))
    owner_id = _as_text(
        body.get("OwnerID") if "OwnerID" in body else body.get("ownerId")
    )
    if not owner_id:
        owner_id = owner

    item = {
        "SiteID": site_id,
        "SiteName": site_name,
        "Owner": owner,
        "OwnerID": owner_id,
        "MgmtCompany": _as_text(
            body.get("MgmtCompany")
            if "MgmtCompany" in body
            else body.get("mgmtCompany")
        ),
        "Address": _as_text(
            body.get("Address") if "Address" in body else body.get("address")
        ),
        "City": _as_text(body.get("City") if "City" in body else body.get("city")),
        "State": _as_text(body.get("State") if "State" in body else body.get("state")),
        "Zip": _as_text(body.get("Zip") if "Zip" in body else body.get("zip")),
        "SystemType": system_type,
        "Status": status or "Online",
        "Systems": systems,
    }
    return item, None


def save_site(item: dict, *, mode: str = "upsert") -> dict:
    """Write a site to DynamoDB. mode: create | update | upsert."""
    from botocore.exceptions import ClientError

    # Prefer live NOVARASystems count/status over any client-supplied Systems value.
    try:
        summary = summarize_systems_by_site().get(
            str(item.get("SiteID") or ""), {"count": 0, "statuses": []}
        )
        item["Systems"] = int(summary.get("count") or 0)
        derived = derive_site_status_from_systems(summary.get("statuses") or [])
        if derived:
            item["Status"] = derived
    except Exception:  # noqa: BLE001
        traceback.print_exc()

    table = dynamodb_table(SITES_TABLE_NAME)
    kwargs = {"Item": item}
    if mode == "create":
        kwargs["ConditionExpression"] = "attribute_not_exists(SiteID)"
    elif mode == "update":
        kwargs["ConditionExpression"] = "attribute_exists(SiteID)"

    try:
        table.put_item(**kwargs)
    except ClientError as exc:
        code = (exc.response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            if mode == "create":
                raise ValueError(f"SiteID '{item['SiteID']}' already exists") from exc
            if mode == "update":
                raise LookupError(f"SiteID '{item['SiteID']}' was not found") from exc
        raise

    return {
        "ok": True,
        "table": SITES_TABLE_NAME,
        "site": normalize_site(item),
    }


def to_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def downsample(points: list[dict], max_points: int) -> list[dict]:
    if len(points) <= max_points:
        return points
    if max_points < 3:
        return points[:max_points]
    step = (len(points) - 1) / (max_points - 1)
    sampled = []
    for i in range(max_points):
        idx = round(i * step)
        sampled.append(points[idx])
    return sampled


def query_readings(site_id: str, days: int, system_id: str | None = None) -> dict:
    from boto3.dynamodb.conditions import Attr, Key

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    start_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_iso = end.strftime("%Y-%m-%dT%H:%M:%SZ")
    # Include composite keys like ``{end_iso}#SYS001`` (lexicographically after end_iso).
    end_bound = end_iso + "\uffff"

    table = dynamodb_table(TABLE_NAME)
    items = []
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("SiteID").eq(site_id)
        & Key("TimestampUTC").between(start_iso, end_bound),
        "ScanIndexForward": True,
    }
    if system_id:
        # Prefer exact SystemID match; also keep legacy rows that lack SystemID
        # only when no system filter is requested.
        query_kwargs["FilterExpression"] = Attr("SystemID").eq(system_id)

    while True:
        response = table.query(**query_kwargs)
        items.extend(response.get("Items", []))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        query_kwargs["ExclusiveStartKey"] = last_key

    points = []
    for item in items:
        raw_timestamp = item.get("TimestampUTC")
        if not raw_timestamp:
            continue
        timestamp, key_system = split_reading_sort_key(str(raw_timestamp))
        if not timestamp:
            continue
        point = {
            "t": timestamp,
            "t1": to_float(item.get("T1")),
            "t2": to_float(item.get("T2")),
        }
        item_system = item.get("SystemID") or item.get("systemId") or key_system
        if item_system:
            point["systemId"] = str(item_system)
        points.append(point)

    if len(points) > MAX_POINTS:
        points = downsample(points, MAX_POINTS)

    last_update = points[-1]["t"] if points else None
    result = {
        "points": points,
        "lastUpdate": last_update,
        "siteId": site_id,
        "days": days,
        "count": len(points),
    }
    if system_id:
        result["systemId"] = system_id
    return result


def _query_params(event: dict) -> dict[str, list[str]]:
    params = event.get("queryStringParameters") or {}
    if params:
        # API Gateway / Function URL may provide a flat dict of strings.
        return {k: [str(v)] for k, v in params.items() if v is not None}

    raw = event.get("rawQueryString") or ""
    if raw:
        return parse_qs(raw, keep_blank_values=True)

    multi = event.get("multiValueQueryStringParameters") or {}
    if multi:
        return {k: [str(x) for x in values] for k, values in multi.items()}
    return {}


def _request_path(event: dict) -> str:
    path = (
        event.get("rawPath")
        or event.get("path")
        or (event.get("requestContext") or {}).get("http", {}).get("path")
        or ""
    )
    # Some proxies put the mapped path under pathParameters.proxy.
    if (not path or path == "/") and isinstance(event.get("pathParameters"), dict):
        proxy = event["pathParameters"].get("proxy")
        if proxy:
            path = str(proxy)
            if not path.startswith("/"):
                path = f"/{path}"
            # Prefer /api/... when the proxy value omitted the prefix.
            if not path.startswith("/api/") and path.split("/", 2)[1] in {
                "users",
                "user",
                "login",
                "session",
                "sites",
                "systems",
                "owners",
                "leads",
                "readings",
                "savings",
                "health",
                "mgmt-companies",
            }:
                path = f"/api{path}"
    # Strip stage prefixes such as /prod/api/sites
    for prefix in ("/prod/", "/Stage/", "/stage/", "/$default/"):
        if path.startswith(prefix):
            path = "/" + path.split("/", 2)[-1]
            break
    return path.rstrip("/") or "/"


def _request_body(event: dict) -> Any:
    body = event.get("body")
    if body is None or body == "":
        return {}
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8")
    if isinstance(body, dict):
        return body
    if isinstance(body, str):
        trimmed = body.strip()
        if not trimmed:
            return {}
        return json.loads(trimmed)
    return {}


def handle_readings_request(params: dict[str, list[str]]) -> tuple[int, dict]:
    site_id = (params.get("siteId") or [DEFAULT_SITE_ID])[0] or DEFAULT_SITE_ID
    system_id = (params.get("systemId") or params.get("SystemID") or [""])[0] or ""
    system_id = str(system_id).strip()
    try:
        days = int((params.get("days") or ["7"])[0])
    except ValueError:
        return 400, {"error": "days must be an integer"}
    if days not in (3, 7, 30):
        return 400, {"error": "days must be one of 3, 7, or 30"}

    try:
        return 200, query_readings(site_id, days, system_id or None)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load readings from DynamoDB",
            "detail": str(exc),
        }


# Demo portfolio used until verified savings are calculated from NOVARAReadings.
DEMO_SAVINGS_SITES = (
    {
        "siteId": "SITE001",
        "name": "Vista Springs",
        "systemType": "Domestic Hot Water",
        "savingsPct": 34.2,
        "verifiedSavings": 42850.0,
        "period": "Rolling 12 months",
    },
    {
        "siteId": "SITE002",
        "name": "Highlander Pointe",
        "systemType": "Boiler System",
        "savingsPct": 31.8,
        "verifiedSavings": 38920.0,
        "period": "Rolling 12 months",
    },
    {
        "siteId": "SITE003",
        "name": "La Verne Pool",
        "systemType": "Pool Heating",
        "savingsPct": 28.4,
        "verifiedSavings": 21450.0,
        "period": "Rolling 12 months",
    },
    {
        "siteId": "SITE004",
        "name": "Solar Thermal Demo",
        "systemType": "Solar Thermal",
        "savingsPct": 22.1,
        "verifiedSavings": 12480.0,
        "period": "Rolling 12 months",
    },
)

SAVINGS_ALLOWED_DAYS = (30, 90, 365)


def build_demo_savings(days: int) -> dict:
    """Build a clean portfolio savings series for charts (demo until calc exists)."""
    end = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
    sites = [dict(site) for site in DEMO_SAVINGS_SITES]
    annual_total = sum(float(site["verifiedSavings"]) for site in sites)
    # Scale annual verified savings into the selected window with mild daily variation.
    window_total = annual_total * (days / 365.0)
    baseline_daily = window_total / max(days, 1)

    points: list[dict] = []
    cumulative = 0.0
    for offset in range(days, 0, -1):
        day = end - timedelta(days=offset - 1)
        # Deterministic variation so charts look professional and stable across reloads.
        wave = 1.0 + 0.12 * ((offset % 7) - 3) / 3.0
        weekend = 0.92 if day.weekday() >= 5 else 1.0
        seasonal = 1.0 + 0.08 * ((day.timetuple().tm_yday % 45) - 22) / 22.0
        daily = round(baseline_daily * wave * weekend * seasonal, 2)
        if daily < 0:
            daily = 0.0
        cumulative = round(cumulative + daily, 2)
        points.append(
            {
                "t": day.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "daily": daily,
                "cumulative": cumulative,
            }
        )

    # Align site window totals to the chart window while preserving annual % / dollars.
    scale = days / 365.0
    for site in sites:
        site["windowSavings"] = round(float(site["verifiedSavings"]) * scale, 2)

    avg_pct = round(
        sum(float(site["savingsPct"]) for site in sites) / max(len(sites), 1),
        1,
    )
    last_update = points[-1]["t"] if points else None
    return {
        "points": points,
        "sites": sites,
        "summary": {
            "totalSavings": round(cumulative, 2),
            "annualSavings": round(annual_total, 2),
            "avgSavingsPct": avg_pct,
            "siteCount": len(sites),
        },
        "lastUpdate": last_update,
        "days": days,
        "count": len(points),
        "source": "demo",
    }


def handle_savings_request(params: dict[str, list[str]]) -> tuple[int, dict]:
    try:
        days = int((params.get("days") or ["30"])[0])
    except ValueError:
        return 400, {"error": "days must be an integer"}
    if days not in SAVINGS_ALLOWED_DAYS:
        return 400, {"error": "days must be one of 30, 90, or 365"}

    try:
        # Verified savings calculation from NOVARAReadings is not available yet.
        # Serve deterministic demo data so Savings Graphs render usefully.
        return 200, build_demo_savings(days)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load savings data",
            "detail": str(exc),
        }



DIRECTORY_WRITE_ROLES = ("aem", "sales")
FULL_SITE_ROLES = ("aem", "sales")


def _session_role(user: dict | None) -> str:
    return str((user or {}).get("role") or "").strip().lower()


def require_session(
    headers: dict | None, message: str = "Sign in to continue."
) -> tuple[dict | None, tuple[int, dict] | None]:
    """Return (user, None) for a valid active session, else (None, (401, error))."""
    user, error = optional_auth_user(headers)
    if error or not user:
        return None, (401, {"error": error or message})
    return user, None


def authorize_aem_admin(
    headers: dict | None, message: str
) -> tuple[int, dict] | None:
    _actor, denied = _user_admin(headers)
    if denied is not None:
        status, _payload = denied
        if status == 403:
            return 403, {"error": message}
        return denied
    return None


def authorize_directory_write(
    headers: dict | None, label: str
) -> tuple[int, dict] | None:
    user, denied = require_session(headers, f"Sign in to manage {label}.")
    if denied is not None:
        return denied
    if _session_role(user) not in DIRECTORY_WRITE_ROLES:
        return 403, {
            "error": f"Only AEM administrators and sales users can manage {label}."
        }
    return None


def _mgmt_company_keys_for_user(user: dict) -> set[str]:
    """Lower-cased MgmtCompanyIDs and names that identify a mgmt user's company."""
    keys: set[str] = set()
    company = _as_text(user.get("company") or "").strip()
    if company:
        keys.add(company.casefold())
    user_id = _as_text(user.get("userId") or "")
    if user_id:
        try:
            raw = find_user_by_id(user_id) or {}
        except Exception:  # noqa: BLE001
            raw = {}
        for field in ("MgmtCompanyID", "mgmtCompanyId", "MgmtCompany", "mgmtCompany"):
            value = _as_text(raw.get(field) or "").strip()
            if value:
                keys.add(value.casefold())
    try:
        companies = scan_mgmt_companies().get("mgmtCompanies") or []
    except Exception:  # noqa: BLE001
        companies = []
    for row in companies:
        cid = _as_text(row.get("mgmtCompanyId") or "").strip()
        name = _as_text(row.get("name") or row.get("mgmtCompanyName") or "").strip()
        if (cid and cid.casefold() in keys) or (name and name.casefold() in keys):
            if cid:
                keys.add(cid.casefold())
            if name:
                keys.add(name.casefold())
    return keys


def site_scope_for_user(user: dict) -> tuple[str, object]:
    """Return ("all"|"owner"|"mgmt"|"none", scope value) for site visibility."""
    role = _session_role(user)
    if role in FULL_SITE_ROLES:
        return "all", None
    if role == "mgmt":
        return "mgmt", _mgmt_company_keys_for_user(user)
    scope = owner_scope_id(user)
    if role == "owner":
        return "owner", scope or ""
    if scope:
        # Other roles (e.g. contractor) linked to an owner see that owner's sites.
        return "owner", scope
    return "none", None


def site_in_scope(site: dict, kind: str, value: object) -> bool:
    if kind == "all":
        return True
    if kind == "owner":
        return bool(value) and site_belongs_to_owner(site, str(value))
    if kind == "mgmt":
        keys = value if isinstance(value, set) else set()
        if not keys or not isinstance(site, dict):
            return False
        for field in ("mgmtCompanyId", "mgmtCompany", "MgmtCompanyID", "MgmtCompany"):
            text = _as_text(site.get(field) or "").strip().casefold()
            if text and text in keys:
                return True
        return False
    return False


def filter_sites_for_user(payload: dict, user: dict) -> dict:
    kind, value = site_scope_for_user(user)
    if kind == "all":
        return payload
    sites = [
        site
        for site in list(payload.get("sites") or [])
        if site_in_scope(site, kind, value)
    ]
    filtered = dict(payload)
    filtered["sites"] = sites
    filtered["count"] = len(sites)
    if kind == "owner":
        filtered["scopedOwnerId"] = value or ""
    elif kind == "mgmt":
        filtered["scopedMgmtCompany"] = sorted(value) if isinstance(value, set) else []
    return filtered


def authorize_signed_in(
    headers: dict | None, message: str = "Sign in to continue."
) -> tuple[dict | None, tuple[int, dict] | None]:
    """Any active session. Returns (user, None) or (None, (401, error))."""
    return require_session(headers, message)


def authorize_roles(
    headers: dict | None,
    roles: tuple[str, ...],
    *,
    signin_message: str,
    forbidden_message: str,
) -> tuple[dict | None, tuple[int, dict] | None]:
    user, denied = require_session(headers, signin_message)
    if denied is not None:
        return None, denied
    if _session_role(user) not in roles:
        return None, (403, {"error": forbidden_message})
    return user, None


def filter_owners_for_user(payload: dict, user: dict) -> dict:
    """AEM/Sales see every owner; owner-linked users see only their own record."""
    role = _session_role(user)
    if role in DIRECTORY_WRITE_ROLES:
        return payload
    scope = _as_text(user.get("ownerId") or "") if role == "owner" else _as_text(user.get("ownerId") or "")
    owners = []
    if role == "owner" and scope:
        owners = [
            row
            for row in list(payload.get("owners") or [])
            if _as_text(row.get("ownerId") or "") == scope
        ]
    filtered = dict(payload)
    filtered["owners"] = owners
    filtered["count"] = len(owners)
    return filtered


def filter_mgmt_companies_for_user(payload: dict, user: dict) -> dict:
    """AEM/Sales see every company; mgmt users see only their own; others none."""
    role = _session_role(user)
    if role in DIRECTORY_WRITE_ROLES:
        return payload
    companies: list[dict] = []
    if role == "mgmt":
        keys = _mgmt_company_keys_for_user(user)
        for row in list(payload.get("mgmtCompanies") or []):
            cid = _as_text(row.get("mgmtCompanyId") or "").strip().casefold()
            name = _as_text(row.get("name") or row.get("mgmtCompanyName") or "").strip().casefold()
            if (cid and cid in keys) or (name and name in keys):
                companies.append(row)
    filtered = dict(payload)
    filtered["mgmtCompanies"] = companies
    filtered["count"] = len(companies)
    return filtered


def _site_ids_in_scope(user: dict) -> set[str] | None:
    """Upper-cased site IDs visible to user, or None when the user sees all."""
    kind, value = site_scope_for_user(user)
    if kind == "all":
        return None
    if kind == "none" or (kind == "owner" and not value) or (kind == "mgmt" and not value):
        return set()
    sites = scan_sites(include_system_counts=False).get("sites") or []
    return {
        _as_text(site.get("siteId") or "").upper()
        for site in sites
        if site.get("siteId") and site_in_scope(site, kind, value)
    }


def filter_bills_for_user(payload: dict, user: dict) -> tuple[int, dict]:
    allowed = _site_ids_in_scope(user)
    if allowed is None:
        return 200, payload
    if not allowed:
        return 403, {"error": "Your account is not linked to any sites."}
    bills = [
        row
        for row in list(payload.get("bills") or [])
        if _as_text(row.get("siteId") or "").upper() in allowed
    ]
    filtered = dict(payload)
    filtered["bills"] = bills
    filtered["count"] = len(bills)
    return 200, filtered


def handle_sites_request(*, headers: dict | None = None) -> tuple[int, dict]:
    user, denied = require_session(headers, "Sign in to view sites.")
    if denied is not None:
        return denied
    try:
        payload = scan_sites()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load sites from DynamoDB",
            "detail": str(exc),
        }
    return 200, filter_sites_for_user(payload, user)


def handle_site_write_request(
    body: dict | None, *, mode: str, headers: dict | None = None
) -> tuple[int, dict]:
    user, denied = require_session(headers, "Sign in to manage sites.")
    if denied is not None:
        return denied
    item, error = parse_site_payload(body)
    if error:
        return 400, {"error": error}
    kind, value = site_scope_for_user(user)
    if kind == "none" or (kind == "owner" and not value):
        return 403, {"error": "Your account is not linked to any sites."}
    if kind == "owner":
        scope = str(value)
        if mode == "update":
            existing = get_site_item(item["SiteID"])
            if not existing or not site_belongs_to_owner(existing, scope):
                return 403, {"error": "You do not have access to this site."}
        item["Owner"] = scope
        item["OwnerID"] = scope
    elif kind == "mgmt":
        if mode != "update":
            return 403, {"error": "Management company users cannot create sites."}
        existing = get_site_item(item["SiteID"])
        # get_site_item() already returns a normalized site.
        if not existing or not site_in_scope(existing, kind, value):
            return 403, {"error": "You do not have access to this site."}
        # Keep the site with its management company; a mgmt user cannot reassign it.
        item["MgmtCompany"] = _as_text(existing.get("mgmtCompany") or "")
    try:
        return 200, save_site(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save site to DynamoDB",
            "detail": str(exc),
        }


def handle_systems_request(*, headers: dict | None = None) -> tuple[int, dict]:
    user, auth_error = optional_auth_user(headers)
    if auth_error:
        return 401, {"error": auth_error}
    try:
        payload = scan_systems()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load systems from DynamoDB",
            "detail": str(exc),
        }
    scope = owner_scope_id(user)
    if scope is not None:
        payload = filter_systems_by_owner_id(payload, scope)
    return 200, payload


def handle_system_write_request(body: dict | None, *, mode: str) -> tuple[int, dict]:
    item, error = parse_system_payload(body)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_system(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save system to DynamoDB",
            "detail": str(exc),
        }


def _system_id_from_path(path: str) -> str | None:
    """Extract SystemID from /api/systems/{id} (or /systems/{id})."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/systems/", "/systems/"):
        if marker not in normalized:
            continue
        system_id = normalized.split(marker, 1)[1]
        if system_id and "/" not in system_id:
            return system_id
    return None


def handle_system_delete_request(system_id: str | None) -> tuple[int, dict]:
    system_id = _as_text(system_id)
    if not system_id:
        return 400, {"error": "SystemID is required"}
    try:
        return 200, delete_system(system_id)
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to delete system from DynamoDB",
            "detail": str(exc),
        }


def handle_photos_request(params: dict[str, list[str]]) -> tuple[int, dict]:
    site_id = first_query_value(params, ("siteId", "SiteID", "site_id"))
    system_id = first_query_value(params, ("systemId", "SystemID", "system_id"))
    try:
        return 200, list_photos(site_id=site_id, system_id=system_id)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load photos from DynamoDB",
            "detail": str(exc),
        }


def handle_photo_create_request(body: dict | None) -> tuple[int, dict]:
    """JSON create: metadata only + uploadUrl for a follow-up PUT."""
    item, error = parse_photo_payload(body)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_photo(item)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to create photo metadata",
            "detail": str(exc),
        }


def handle_photo_multipart_create(
    fields: dict[str, str] | None,
    files: list[dict[str, Any]] | None,
) -> tuple[int, dict]:
    """
    Multipart create: accept file(s) + PhotoType + Caption + SiteID + optional SystemID.

    Stores each file immediately (S3 or local) and writes NOVARAPhotos metadata.
    """
    fields = fields or {}
    files = [
        part
        for part in (files or [])
        if isinstance(part, dict) and (part.get("data") is not None)
    ]
    if not files:
        return 400, {
            "error": (
                "At least one image file is required "
                "(form field name: file, files, or photo)"
            )
        }

    created: list[dict] = []
    for part in files:
        filename = _as_text(part.get("filename")) or "photo.jpg"
        content_type = _guess_photo_content_type(
            filename, part.get("content_type")
        )
        if not content_type:
            return 400, {
                "error": (
                    "Each file must be an image type "
                    "(jpeg, png, gif, webp, heic)"
                )
            }
        payload = {
            "SiteID": fields.get("SiteID") or fields.get("siteId"),
            "SystemID": fields.get("SystemID") or fields.get("systemId"),
            "PhotoType": fields.get("PhotoType") or fields.get("photoType"),
            "Caption": fields.get("Caption") or fields.get("caption"),
            "UploadedBy": fields.get("UploadedBy") or fields.get("uploadedBy"),
            "ContentType": content_type,
            "FileName": filename,
        }
        item, error = parse_photo_payload(payload)
        if error:
            return 400, {"error": error}
        try:
            result = save_photo_with_file(
                item,
                bytes(part.get("data") or b""),
                content_type=content_type,
            )
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return 500, {
                "error": "Failed to upload photo",
                "detail": str(exc),
            }
        created.append(result["photo"])

    return 200, {
        "ok": True,
        "table": PHOTOS_TABLE_NAME,
        "storage": photos_storage_mode(),
        "count": len(created),
        "photos": created,
        "photo": created[0],
        "uploaded": True,
    }


def handle_photo_delete_request(photo_id: str | None) -> tuple[int, dict]:
    photo_id = _as_text(photo_id)
    if not photo_id:
        return 400, {"error": "PhotoID is required"}
    try:
        return 200, delete_photo(photo_id)
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to delete photo",
            "detail": str(exc),
        }


def _photo_id_from_path(path: str) -> str | None:
    """Extract PhotoID from /api/photos/{id} (not /content or /upload)."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/photos/", "/photos/"):
        if marker not in normalized:
            continue
        remainder = normalized.split(marker, 1)[1]
        if not remainder or "/" in remainder:
            return None
        return unquote(remainder).strip()
    return None


def _photo_content_id_from_path(path: str) -> str | None:
    """Extract PhotoID from /api/photos/{id}/content."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/photos/", "/photos/"):
        if marker not in normalized:
            continue
        remainder = normalized.split(marker, 1)[1]
        if not remainder.endswith("/content"):
            continue
        photo_id = remainder[: -len("/content")]
        if photo_id and "/" not in photo_id:
            return unquote(photo_id).strip()
    return None


def _local_upload_key_from_path(path: str) -> str | None:
    """Extract S3 key from /api/photos/upload/{key...}."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/photos/upload/", "/photos/upload/"):
        if marker not in normalized:
            continue
        key = normalized.split(marker, 1)[1]
        key = unquote(key).lstrip("/")
        if not key or ".." in key.split("/"):
            return None
        return key
    return None


def first_query_value(params: dict[str, list[str]], keys: tuple[str, ...]) -> str:
    for key in keys:
        values = params.get(key)
        if not values:
            continue
        value = _as_text(values[0] if isinstance(values, list) else values)
        if value:
            return value
    return ""


def handle_owners_request(*, headers: dict | None = None) -> tuple[int, dict]:
    user, denied = authorize_signed_in(headers, "Sign in to view owners.")
    if denied is not None:
        return denied
    try:
        return 200, filter_owners_for_user(scan_owners(), user)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load owners from DynamoDB",
            "detail": str(exc),
        }


def _owner_id_from_path(path: str) -> str | None:
    """Extract OwnerID from /api/owners/{id} (or /owners/{id})."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/owners/", "/owners/"):
        if marker not in normalized:
            continue
        owner_id = normalized.split(marker, 1)[1]
        if owner_id and "/" not in owner_id:
            return owner_id
    return None


def handle_owner_write_request(
    body: dict | None,
    *,
    mode: str,
    owner_id: str | None = None,
    headers: dict | None = None,
) -> tuple[int, dict]:
    denied = authorize_directory_write(headers, "owners")
    if denied is not None:
        return denied
    payload = dict(body or {}) if isinstance(body, dict) else body
    if owner_id:
        if not isinstance(payload, dict):
            payload = {}
        else:
            payload = dict(payload)
        body_id = _as_text(
            payload.get("OwnerID") if "OwnerID" in payload else payload.get("ownerId")
        )
        if body_id and body_id != owner_id:
            return 400, {"error": "OwnerID in path and body must match"}
        payload["OwnerID"] = owner_id

    item, error = parse_owner_payload(payload)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_owner(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save owner to DynamoDB",
            "detail": str(exc),
        }


def handle_owner_delete_request(
    owner_id: str | None, *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_directory_write(headers, "owners")
    if denied is not None:
        return denied
    owner_id = _as_text(owner_id)
    if not owner_id:
        return 400, {"error": "OwnerID is required"}
    try:
        return 200, delete_owner(owner_id)
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except ValueError as exc:
        message = str(exc)
        if message == OWNER_LINKED_SITES_ERROR:
            return 409, {"error": message}
        return 400, {"error": message}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to delete owner from DynamoDB",
            "detail": str(exc),
        }


def handle_mgmt_companies_request(
    *, headers: dict | None = None
) -> tuple[int, dict]:
    user, denied = authorize_signed_in(headers, "Sign in to view management companies.")
    if denied is not None:
        return denied
    try:
        return 200, filter_mgmt_companies_for_user(scan_mgmt_companies(), user)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load management companies from DynamoDB",
            "detail": str(exc),
        }


def _mgmt_company_id_from_path(path: str) -> str | None:
    """Extract MgmtCompanyID from /api/mgmt-companies/{id} (or /mgmt-companies/{id})."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/mgmt-companies/", "/mgmt-companies/"):
        if marker not in normalized:
            continue
        company_id = normalized.split(marker, 1)[1]
        if company_id and "/" not in company_id:
            return company_id
    return None


def handle_mgmt_company_write_request(
    body: dict | None,
    *,
    mode: str,
    company_id: str | None = None,
    headers: dict | None = None,
) -> tuple[int, dict]:
    denied = authorize_directory_write(headers, "management companies")
    if denied is not None:
        return denied
    payload = dict(body or {}) if isinstance(body, dict) else body
    if company_id:
        if not isinstance(payload, dict):
            payload = {}
        else:
            payload = dict(payload)
        body_id = _as_text(
            payload.get("MgmtCompanyID")
            if "MgmtCompanyID" in payload
            else payload.get("mgmtCompanyId")
        )
        if body_id and body_id != company_id:
            return 400, {"error": "MgmtCompanyID in path and body must match"}
        payload["MgmtCompanyID"] = company_id

    item, error = parse_mgmt_company_payload(payload)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_mgmt_company(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save management company to DynamoDB",
            "detail": str(exc),
        }


LEADS_ALLOWED_ROLES = ("aem", "sales")


def authorize_leads_access(
    headers: dict | None,
) -> tuple[int, dict] | None:
    """Require an active AEM or Sales session for any leads route.

    Returns None when access is allowed, otherwise a (status, payload) error.
    """
    user, error = optional_auth_user(headers)
    if error or not user:
        return 401, {"error": error or "Sign in to view leads."}
    role = str(user.get("role") or "").strip().lower()
    if role not in LEADS_ALLOWED_ROLES:
        return 403, {
            "error": "Leads are available to AEM administrators and sales users."
        }
    return None


def handle_leads_request(
    *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_leads_access(headers)
    if denied is not None:
        return denied
    try:
        return 200, scan_leads()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load leads from DynamoDB",
            "detail": str(exc),
        }


def _lead_id_from_path(path: str) -> str | None:
    """Extract LeadID from /api/leads/{id} (or /leads/{id})."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/leads/", "/leads/"):
        if marker not in normalized:
            continue
        lead_id = normalized.split(marker, 1)[1]
        if lead_id and "/" not in lead_id:
            return lead_id
    return None


def handle_lead_write_request(
    body: dict | None,
    *,
    mode: str,
    lead_id: str | None = None,
    headers: dict | None = None,
) -> tuple[int, dict]:
    denied = authorize_leads_access(headers)
    if denied is not None:
        return denied
    payload = dict(body or {}) if isinstance(body, dict) else body
    if lead_id:
        if not isinstance(payload, dict):
            payload = {}
        else:
            payload = dict(payload)
        body_id = _as_text(
            payload.get("LeadID") if "LeadID" in payload else payload.get("leadId")
        )
        if body_id and body_id != lead_id:
            return 400, {"error": "LeadID in path and body must match"}
        payload["LeadID"] = lead_id

    item, error = parse_lead_payload(payload)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_lead(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save lead to DynamoDB",
            "detail": str(exc),
        }


def handle_utilityapi_settings_request(
    *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(
        headers, "Only an AEM administrator can view UtilityAPI settings."
    )
    if denied is not None:
        return denied
    try:
        return 200, get_utilityapi_settings()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load UtilityAPI settings from DynamoDB",
            "detail": str(exc),
        }


def handle_utilityapi_settings_write_request(
    body: dict | None, *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(
        headers, "Only an AEM administrator can change UtilityAPI settings."
    )
    if denied is not None:
        return denied
    try:
        existing = get_utilityapi_settings_item()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load UtilityAPI settings from DynamoDB",
            "detail": str(exc),
        }
    item, error = parse_utilityapi_settings_payload(body, existing)
    if error:
        return 400, {"error": error}
    try:
        return 200, save_utilityapi_settings(item)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save UtilityAPI settings to DynamoDB",
            "detail": str(exc),
        }


def handle_utility_bills_request(
    params: dict[str, list[str]] | None = None,
    *,
    headers: dict | None = None,
) -> tuple[int, dict]:
    user, denied = authorize_signed_in(headers, "Sign in to view utility bills.")
    if denied is not None:
        return denied
    params = params or {}
    site_values = params.get("siteId") or params.get("SiteID") or []
    site_id = site_values[0] if site_values else None
    try:
        payload = scan_utility_bills(site_id=site_id)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load utility bills from DynamoDB",
            "detail": str(exc),
        }
    try:
        return filter_bills_for_user(payload, user)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to scope utility bills",
            "detail": str(exc),
        }


def handle_utility_bill_write_request(
    body: dict | None,
    *,
    mode: str,
    headers: dict | None = None,
) -> tuple[int, dict]:
    _user, denied = authorize_roles(
        headers,
        DIRECTORY_WRITE_ROLES,
        signin_message="Sign in to manage utility bills.",
        forbidden_message="Only AEM administrators and sales users can manage utility bills.",
    )
    if denied is not None:
        return denied
    item, error = parse_utility_bill_payload(
        body, require_record_id=(mode == "update")
    )
    if error:
        return 400, {"error": error}
    try:
        return 200, save_utility_bill(item, mode=mode)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to save utility bill to DynamoDB",
            "detail": str(exc),
        }


def handle_users_request(
    params: dict[str, list[str]] | None = None, *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(headers, "Only an AEM administrator can view users.")
    if denied is not None:
        return denied
    params = params or {}
    status_values = params.get("status") or params.get("Status") or []
    status = status_values[0] if status_values else None
    try:
        return 200, scan_users(status=status)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load users from DynamoDB",
            "detail": str(exc),
        }


def handle_signup_request(body: dict | None) -> tuple[int, dict]:
    item, error = parse_signup_payload(body)
    if error:
        return 400, {"error": error}
    try:
        return 201, create_user_from_signup(item)
    except ValueError as exc:
        return 409, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to create user in DynamoDB",
            "detail": str(exc),
        }


def handle_login_request(body: dict | None) -> tuple[int, dict]:
    if not isinstance(body, dict):
        return 400, {"error": "JSON body is required"}
    email = _as_text(body.get("Email") if "Email" in body else body.get("email")).lower()
    password = body.get("Password") if "Password" in body else body.get("password")
    password_text = "" if password is None else str(password)
    if not email:
        return 400, {"error": "Email is required"}
    if not password_text:
        return 400, {"error": "Password is required"}
    try:
        return 200, authenticate_user(email, password_text)
    except PermissionError as exc:
        return 403, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to authenticate user",
            "detail": str(exc),
        }


def _bearer_token_from_headers(headers: dict | None) -> str:
    if not isinstance(headers, dict):
        return ""
    # API Gateway may lowercase header names.
    for key, value in headers.items():
        if str(key).lower() != "authorization":
            continue
        text = str(value or "").strip()
        if text.lower().startswith("bearer "):
            return text[7:].strip()
        return text
    return ""


def handle_session_request(
    *, headers: dict | None = None, params: dict | None = None
) -> tuple[int, dict]:
    token = _bearer_token_from_headers(headers)
    if not token and isinstance(params, dict):
        token = _as_text((params.get("token") or [""])[0])
    if not token:
        return 401, {"error": "Authorization bearer token is required"}
    try:
        user = resolve_session_token(token)
        return 200, {
            "ok": True,
            "table": USERS_TABLE_NAME,
            "user": user,
            "message": "Session is valid.",
        }
    except PermissionError as exc:
        return 401, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to validate session",
            "detail": str(exc),
        }


def _user_id_from_path(path: str) -> str | None:
    """Extract UserID from /api/users/{id} (not signup/login/status suffixes)."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/users/", "/users/"):
        if marker not in normalized:
            continue
        remainder = normalized.split(marker, 1)[1]
        if not remainder or "/" in remainder:
            return None
        if remainder in ("signup", "login"):
            return None
        return unquote(remainder)
    return None


def _user_status_path_id(path: str) -> str | None:
    """Extract UserID from /api/users/{id}/status."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/users/", "/users/"):
        if marker not in normalized:
            continue
        remainder = normalized.split(marker, 1)[1]
        if not remainder.endswith("/status"):
            return None
        user_id = remainder[: -len("/status")]
        if not user_id or "/" in user_id:
            return None
        if user_id in ("signup", "login"):
            return None
        return unquote(user_id)
    return None



def _user_admin(headers):
    user, error = optional_auth_user(headers)
    if error or not user:
        return None, (401, {"error": error or "Sign in as an administrator."})
    if user.get("role") != "aem":
        return None, (403, {"error": "Only an AEM administrator can manage users."})
    return user, None



def handle_user_delete_request(user_id, *, headers=None):
    actor, error = _user_admin(headers)
    if error:
        return error
    if actor["userId"] == user_id:
        return 409, {"error": "You cannot delete your own administrator account."}
    existing = find_user_by_id(user_id)
    if not existing or existing.get("Status") == "Deleted":
        return 404, {"error": "User was not found."}
    current = normalize_user(existing)
    if current["role"] == "aem" and current["status"] == "Active":
        admins = [normalize_user(row) for row in _scan_user_items()]
        if sum(row["role"] == "aem" and row["status"] == "Active" for row in admins) <= 1:
            return 409, {"error": "Keep at least one active administrator."}
    # Only the login record is deleted; customer, site and service records remain.
    # Reserve the ID so future signups cannot inherit references to this user.
    dynamodb_table(USERS_TABLE_NAME).put_item(
        Item={"UserID": user_id, "Status": "Deleted",
              "DeletedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        ConditionExpression="attribute_exists(UserID)")
    return 200, {"ok": True, "deleted": True, "userId": user_id}


def handle_user_edit_request(body, *, user_id, headers=None):
    actor, error = _user_admin(headers)
    if error:
        return error
    if not isinstance(body, dict):
        return 400, {"error": "JSON body is required"}
    existing = find_user_by_id(user_id)
    if not existing:
        return 404, {"error": "User was not found."}
    current = normalize_user(existing)
    name = _as_text(body.get("FullName", current["fullName"]))
    email = _as_text(body.get("Email", current["email"])).lower()
    company = _as_text(body.get("Company", current["company"]))
    role = _as_text(body.get("Role", current["role"])).lower()
    if not name or len(name) > 120 or not _EMAIL_PATTERN.fullmatch(email) or len(email) > 160 or len(company) > 160 or role not in USER_ROLES:
        return 400, {"error": "Enter a name, valid email, company and valid role within the field limits."}
    if actor["userId"] == user_id and role != current["role"]:
        return 409, {"error": "You cannot change your own administrator role."}
    duplicate = find_user_by_email(email)
    if duplicate and normalize_user(duplicate)["userId"] != user_id:
        return 409, {"error": "This email already belongs to another account."}
    if current["role"] == "aem" and current["status"] == "Active" and role != "aem":
        admins = [normalize_user(row) for row in _scan_user_items()]
        if sum(row["role"] == "aem" and row["status"] == "Active" for row in admins) <= 1:
            return 409, {"error": "Keep at least one active administrator."}
    names = {"#name": "FullName", "#email": "Email", "#company": "Company", "#role": "Role"}
    values = {":name": name, ":email": email, ":company": company, ":role": role,
              ":updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    expression = "SET #name=:name, #email=:email, #company=:company, #role=:role, UpdatedAt=:updated"
    if email != current["email"] or role != current["role"]:
        expression += " REMOVE SessionTokenHash, SessionExpiresAt, DecisionTokenHash"
    response = dynamodb_table(USERS_TABLE_NAME).update_item(
        Key={"UserID": user_id}, UpdateExpression=expression,
        ExpressionAttributeNames=names, ExpressionAttributeValues=values,
        ConditionExpression="attribute_exists(UserID)", ReturnValues="ALL_NEW")
    return 200, {"ok": True, "user": normalize_user(response["Attributes"])}


def handle_admin_user_status(body, *, user_id, headers=None):
    # Existing email approval links retain their restricted, one-time decision path.
    token = body and (body.get("DecisionToken") or body.get("decisionToken") or body.get("token"))
    if token:
        return handle_user_status_request(body, user_id=user_id)
    actor, error = _user_admin(headers)
    if error:
        return error
    status = _as_text((body or {}).get("Status") or (body or {}).get("status"))
    target = find_user_by_id(user_id)
    if not target:
        return 404, {"error": "User was not found."}
    if actor["userId"] == user_id and status != "Active":
        return 409, {"error": "You cannot suspend or reject your own administrator account."}
    current = normalize_user(target)
    if current["role"] == "aem" and current["status"] == "Active" and status != "Active":
        admins = [normalize_user(row) for row in _scan_user_items()]
        if sum(row["role"] == "aem" and row["status"] == "Active" for row in admins) <= 1:
            return 409, {"error": "Keep at least one active administrator."}
    return handle_user_status_request(body, user_id=user_id)


def handle_user_status_request(
    body: dict | None, *, user_id: str
) -> tuple[int, dict]:
    if not isinstance(body, dict):
        return 400, {"error": "JSON body is required"}
    status = _as_text(
        body.get("Status") if "Status" in body else body.get("status")
    )
    rejection_reason = body.get("RejectionReason")
    if rejection_reason is None:
        rejection_reason = body.get("rejectionReason")
    if rejection_reason is None:
        rejection_reason = body.get("reason")
    decision_token = _as_text(
        body.get("DecisionToken")
        if "DecisionToken" in body
        else body.get("decisionToken")
        if "decisionToken" in body
        else body.get("token")
    )
    send_flag = body.get("SendRejectionEmail")
    if send_flag is None:
        send_flag = body.get("sendRejectionEmail")
    if send_flag is None:
        send_rejection_email = True
    else:
        send_rejection_email = bool(send_flag)
    try:
        return 200, update_user_status(
            user_id,
            status,
            rejection_reason=(
                None if rejection_reason is None else str(rejection_reason)
            ),
            send_rejection_email=send_rejection_email,
            decision_token=decision_token or None,
        )
    except PermissionError as exc:
        return 403, {"error": str(exc)}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to update user status in DynamoDB",
            "detail": str(exc),
        }


def handle_preapproved_list_request(
    *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(
        headers, "Only an AEM administrator can view pre-approved emails."
    )
    if denied is not None:
        return denied
    try:
        emails = list_preapproved_emails()
        return 200, {
            "ok": True,
            "table": PREAPPROVED_TABLE_NAME,
            "count": len(emails),
            "preapprovedEmails": emails,
            "adminAlertEmail": ADMIN_ALERT_EMAIL,
        }
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to load pre-approved emails",
            "detail": str(exc),
        }


def handle_preapproved_add_request(
    body: dict | None, *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(
        headers, "Only an AEM administrator can change pre-approved emails."
    )
    if denied is not None:
        return denied
    if not isinstance(body, dict):
        return 400, {"error": "JSON body is required"}
    email = _as_text(body.get("Email") if "Email" in body else body.get("email"))
    try:
        return 201, add_preapproved_email(email)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to add pre-approved email",
            "detail": str(exc),
        }


def handle_preapproved_remove_request(
    email: str, *, headers: dict | None = None
) -> tuple[int, dict]:
    denied = authorize_aem_admin(
        headers, "Only an AEM administrator can change pre-approved emails."
    )
    if denied is not None:
        return denied
    try:
        return 200, remove_preapproved_email(email)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    except LookupError as exc:
        return 404, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return 500, {
            "error": "Failed to remove pre-approved email",
            "detail": str(exc),
        }


def _preapproved_email_from_path(path: str) -> str | None:
    """Extract email from /api/users/preapproved/{email}."""
    normalized = path if path.startswith("/") else f"/{path}"
    for marker in ("/api/users/preapproved/", "/users/preapproved/"):
        if marker not in normalized:
            continue
        remainder = normalized.split(marker, 1)[1]
        if not remainder or "/" in remainder:
            return None
        return unquote(remainder).strip().lower()
    return None


def handle_pool_recommend_request(body: dict | None) -> tuple[int, dict]:
    """Return a NOVARA Pool heater schedule recommendation."""
    if not isinstance(body, dict):
        return 400, {"error": "Request body must be a JSON object"}

    try:
        cfg = PoolConfig(
            system_id=str(body.get("system_id") or body.get("systemId") or "pool"),
            length_ft=float(body.get("length_ft", body.get("lengthFt", 40))),
            width_ft=float(body.get("width_ft", body.get("widthFt", 20))),
            avg_depth_ft=float(body.get("avg_depth_ft", body.get("avgDepthFt", 5))),
            target_setpoint_f=float(
                body.get("target_setpoint_f", body.get("targetSetpointF", 82))
            ),
            heater_input_btu_h=float(
                body.get("heater_input_btu_h", body.get("heaterInputBtuH", 400000))
            ),
            heater_efficiency=float(
                body.get("heater_efficiency", body.get("heaterEfficiency", 0.82))
            ),
        )

        site = {
            "T_air_f": float(body.get("T_air_f", body.get("airTempF", 70))),
            "rh_pct": float(body.get("rh_pct", body.get("humidityPct", 50))),
            "wind_mph": float(body.get("wind_mph", body.get("windMph", 5))),
            "solar_W_m2": float(body.get("solar_W_m2", body.get("solarWM2", 0))),
            "cloud_frac": float(body.get("cloud_frac", body.get("cloudFrac", 0.3))),
            "precip_mm": float(body.get("precip_mm", body.get("precipMm", 0))),
        }

        pool_temp_f = float(
            body.get("pool_temp_f", body.get("poolTempF", cfg.target_setpoint_f))
        )

        result = recommend_heater_schedule(
            cfg,
            pool_temp_f,
            site,
            system_id=cfg.system_id,
        )

        if hasattr(result, "model_dump"):
            payload = result.model_dump()
        elif hasattr(result, "dict"):
            payload = result.dict()
        else:
            payload = result

        return 200, json_safe(payload)

    except (TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        _LOGGER.exception("Pool recommendation failed")
        return 500, {"error": str(exc)}


def handle_health_request() -> tuple[int, dict]:
    return 200, {
        "ok": True,
        "table": TABLE_NAME,
        "sitesTable": SITES_TABLE_NAME,
        "systemsTable": SYSTEMS_TABLE_NAME,
        "photosTable": PHOTOS_TABLE_NAME,
        "photosBucket": PHOTOS_BUCKET_NAME or None,
        "photosStorage": photos_storage_mode(),
        "ownersTable": OWNERS_TABLE_NAME,
        "mgmtCompaniesTable": MGMT_COMPANIES_TABLE_NAME,
        "leadsTable": LEADS_TABLE_NAME,
        "usersTable": USERS_TABLE_NAME,
        "preapprovedTable": PREAPPROVED_TABLE_NAME,
        "settingsTable": SETTINGS_TABLE_NAME,
        "utilityBillsTable": UTILITY_BILLS_TABLE_NAME,
    }


def route_request(
    method: str,
    path: str,
    params: dict[str, list[str]],
    body: dict | None = None,
    *,
    headers: dict | None = None,
) -> tuple[int, dict]:
    method = (method or "GET").upper()
    if method == "OPTIONS":
        return 204, {}

    normalized = path if path.startswith("/") else f"/{path}"
    # Tolerate accidental trailing path noise from proxies.
    while "//" in normalized:
        normalized = normalized.replace("//", "/")
    normalized = normalized.rstrip("/") or "/"
    if normalized.endswith("/api/pool/recommend") or normalized == "/pool/recommend":
        if method != "POST":
            return 405, {"error": "Method not allowed"}
        return handle_pool_recommend_request(body)
    if normalized.endswith("/api/readings") or normalized == "/readings":
        if method != "GET":
            return 405, {"error": "Method not allowed"}
        return handle_readings_request(params)
    if normalized.endswith("/api/savings") or normalized == "/savings":
        if method != "GET":
            return 405, {"error": "Method not allowed"}
        return handle_savings_request(params)
    if normalized.endswith("/api/sites") or normalized == "/sites":
        if method == "GET":
            return handle_sites_request(headers=headers)
        if method == "POST":
            return handle_site_write_request(body, mode="create", headers=headers)
        if method == "PUT":
            return handle_site_write_request(body, mode="update", headers=headers)
        return 405, {"error": "Method not allowed"}
    if normalized.endswith("/api/systems") or normalized == "/systems":
        if method == "GET":
            return handle_systems_request(headers=headers)
        if method == "POST":
            return handle_system_write_request(body, mode="create")
        if method == "PUT":
            return handle_system_write_request(body, mode="update")
        return 405, {"error": "Method not allowed"}
    system_path_id = _system_id_from_path(normalized)
    if system_path_id is not None:
        if method == "DELETE":
            return handle_system_delete_request(system_path_id)
        if method == "PUT":
            payload = dict(body or {}) if isinstance(body, dict) else {}
            payload["SystemID"] = system_path_id
            return handle_system_write_request(payload, mode="update")
        return 405, {"error": "Method not allowed"}
    if normalized.endswith("/api/photos") or normalized == "/photos":
        if method == "GET":
            return handle_photos_request(params)
        if method == "POST":
            return handle_photo_create_request(body)
        return 405, {"error": "Method not allowed"}
    photo_content_id = _photo_content_id_from_path(normalized)
    if photo_content_id is not None:
        # Binary content is handled by the HTTP adapters; JSON route returns metadata.
        if method != "GET":
            return 405, {"error": "Method not allowed"}
        item = get_photo_item(photo_content_id)
        if not item:
            return 404, {"error": f"PhotoID '{photo_content_id}' was not found"}
        return 200, {
            "ok": True,
            "photo": normalize_photo(item),
            "contentPath": True,
        }
    photo_path_id = _photo_id_from_path(normalized)
    if photo_path_id is not None:
        if method == "DELETE":
            return handle_photo_delete_request(photo_path_id)
        if method == "GET":
            item = get_photo_item(photo_path_id)
            if not item:
                return 404, {"error": f"PhotoID '{photo_path_id}' was not found"}
            return 200, {
                "ok": True,
                "photo": normalize_photo(item),
            }
        return 405, {"error": "Method not allowed"}
    if normalized.endswith("/api/owners") or normalized == "/owners":
        if method == "GET":
            return handle_owners_request(headers=headers)
        if method == "POST":
            return handle_owner_write_request(body, mode="create", headers=headers)
        if method == "PUT":
            return handle_owner_write_request(body, mode="update", headers=headers)
        return 405, {"error": "Method not allowed"}
    owner_path_id = _owner_id_from_path(normalized)
    if owner_path_id is not None:
        if method == "DELETE":
            return handle_owner_delete_request(owner_path_id, headers=headers)
        if method == "PUT":
            return handle_owner_write_request(
                body, mode="update", owner_id=owner_path_id, headers=headers
            )
        return 405, {"error": "Method not allowed"}
    if (
        normalized.endswith("/api/mgmt-companies")
        or normalized == "/mgmt-companies"
    ):
        if method == "GET":
            return handle_mgmt_companies_request(headers=headers)
        if method == "POST":
            return handle_mgmt_company_write_request(body, mode="create", headers=headers)
        if method == "PUT":
            return handle_mgmt_company_write_request(body, mode="update", headers=headers)
        return 405, {"error": "Method not allowed"}
    mgmt_company_path_id = _mgmt_company_id_from_path(normalized)
    if mgmt_company_path_id is not None:
        if method == "DELETE":
            return handle_mgmt_company_delete_request(mgmt_company_path_id, headers=headers)
        if method == "PUT":
            return handle_mgmt_company_write_request(
                body, mode="update", company_id=mgmt_company_path_id, headers=headers
            )
        return 405, {"error": "Method not allowed"}
    if normalized.endswith("/api/leads") or normalized == "/leads":
        if method == "GET":
            return handle_leads_request(headers=headers)
        if method == "POST":
            return handle_lead_write_request(body, mode="create", headers=headers)
        if method == "PUT":
            return handle_lead_write_request(body, mode="update", headers=headers)
        return 405, {"error": "Method not allowed"}
    lead_path_id = _lead_id_from_path(normalized)
    if lead_path_id is not None:
        if method == "PUT":
            return handle_lead_write_request(
                body, mode="update", lead_id=lead_path_id, headers=headers
            )
        return 405, {"error": "Method not allowed"}
    if (
        normalized.endswith("/api/settings/utilityapi")
        or normalized == "/settings/utilityapi"
        or normalized.endswith("/api/utilityapi/settings")
        or normalized == "/utilityapi/settings"
    ):
        if method == "GET":
            return handle_utilityapi_settings_request(headers=headers)
        if method == "PUT":
            return handle_utilityapi_settings_write_request(body, headers=headers)
        return 405, {"error": "Method not allowed"}
    if (
        normalized.endswith("/api/utility-bills")
        or normalized == "/utility-bills"
        or normalized.endswith("/api/bills")
        or normalized == "/bills"
    ):
        if method == "GET":
            return handle_utility_bills_request(params, headers=headers)
        if method == "POST":
            return handle_utility_bill_write_request(body, mode="create", headers=headers)
        if method == "PUT":
            return handle_utility_bill_write_request(body, mode="update", headers=headers)
        return 405, {"error": "Method not allowed"}
    if (
        normalized.endswith("/api/users/signup")
        or normalized == "/users/signup"
        or normalized.endswith("/api/user/signup")
        or normalized == "/user/signup"
    ):
        if method != "POST":
            return 405, {"error": "Method not allowed"}
        return handle_signup_request(body)
    if (
        normalized.endswith("/api/users/login")
        or normalized == "/users/login"
        or normalized.endswith("/api/user/login")
        or normalized == "/user/login"
        or normalized.endswith("/api/login")
        or normalized == "/login"
    ):
        if method != "POST":
            return 405, {"error": "Method not allowed"}
        return handle_login_request(body)
    if (
        normalized.endswith("/api/users/session")
        or normalized == "/users/session"
        or normalized.endswith("/api/session")
        or normalized == "/session"
    ):
        if method != "GET":
            return 405, {"error": "Method not allowed"}
        return handle_session_request(headers=headers, params=params)
    if (
        normalized.endswith("/api/users/preapproved")
        or normalized == "/users/preapproved"
    ):
        if method == "GET":
            return handle_preapproved_list_request(headers=headers)
        if method == "POST":
            return handle_preapproved_add_request(body, headers=headers)
        return 405, {"error": "Method not allowed"}
    preapproved_email = _preapproved_email_from_path(normalized)
    if preapproved_email is not None:
        if method == "DELETE":
            return handle_preapproved_remove_request(preapproved_email, headers=headers)
        return 405, {"error": "Method not allowed"}
    user_status_id = _user_status_path_id(normalized)
    if user_status_id is not None:
        if method != "PUT":
            return 405, {"error": "Method not allowed"}
        return handle_admin_user_status(body, user_id=user_status_id, headers=headers)
    if normalized.endswith("/api/users") or normalized == "/users":
        if method == "GET":
            return handle_users_request(params, headers=headers)
        # Alias: POST /api/users creates an account (same as /api/users/signup).
        if method == "POST":
            return handle_signup_request(body)
        return 405, {"error": "Method not allowed"}
    user_path_id = _user_id_from_path(normalized)
    if user_path_id is not None:
        if method == "DELETE":
            return handle_user_delete_request(user_path_id, headers=headers)
        if method == "PUT":
            return handle_user_edit_request(body, user_id=user_path_id, headers=headers)
        return 405, {"error": "Method not allowed"}
    if normalized.endswith("/api/health") or normalized == "/health":
        if method != "GET":
            return 405, {"error": "Method not allowed"}
        return handle_health_request()
    return 404, {
        "error": f"Unknown API path '{path}' for {method}",
        "path": path,
        "method": method,
        "hint": (
            "Supported routes include /api/sites, /api/systems, /api/photos, "
            "/api/owners, /api/mgmt-companies, /api/leads, /api/users, "
            "/api/users/signup, /api/users/login, /api/users/session, "
            "/api/users/preapproved, /api/settings/utilityapi, "
            "/api/utility-bills, /api/readings, /api/savings, and /api/health. "
            "Redeploy novara-api if a known route returns this."
        ),
    }


def api_response(status: int, payload: dict, *, cors: bool = True) -> dict:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
    }
    if cors:
        headers["Access-Control-Allow-Origin"] = "*"
        headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,DELETE,OPTIONS"
    body = "" if status == 204 else json.dumps(payload)
    return {
        "statusCode": status,
        "headers": headers,
        "body": body,
    }


def binary_api_response(
    status: int,
    data: bytes,
    *,
    content_type: str = "application/octet-stream",
    file_name: str | None = None,
    cors: bool = True,
) -> dict:
    headers = {
        "Content-Type": content_type or "application/octet-stream",
        "Cache-Control": "private, max-age=300",
    }
    if file_name:
        headers["Content-Disposition"] = f'inline; filename="{_safe_filename(file_name)}"'
    if cors:
        headers["Access-Control-Allow-Origin"] = "*"
        headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,DELETE,OPTIONS"
    return {
        "statusCode": status,
        "headers": headers,
        "body": base64.b64encode(data or b"").decode("ascii"),
        "isBase64Encoded": True,
    }


def _request_raw_body(event: dict) -> bytes:
    body = event.get("body")
    if body is None:
        return b""
    if isinstance(body, bytes):
        return body
    if event.get("isBase64Encoded"):
        return base64.b64decode(body)
    if isinstance(body, str):
        return body.encode("utf-8")
    return b""


def handle_lambda_event(event: dict, _context=None) -> dict:
    """API Gateway HTTP API / REST / Lambda Function URL entrypoint."""
    sanitize_aws_env()
    request_context = event.get("requestContext") or {}
    http = request_context.get("http") or {}
    method = (
        event.get("httpMethod")
        or http.get("method")
        or event.get("requestContext", {}).get("httpMethod")
        or "GET"
    )
    path = _request_path(event)
    params = _query_params(event)
    headers = event.get("headers") or {}
    normalized = path if path.startswith("/") else f"/{path}"
    while "//" in normalized:
        normalized = normalized.replace("//", "/")
    normalized = normalized.rstrip("/") or "/"

    # Local-storage photo binary upload (PUT /api/photos/upload/{key}).
    upload_key = _local_upload_key_from_path(normalized)
    if upload_key is not None:
        if method == "OPTIONS":
            return api_response(204, {})
        if method != "PUT":
            return api_response(405, {"error": "Method not allowed"})
        try:
            content_type = ""
            for key, value in headers.items():
                if str(key).lower() == "content-type":
                    content_type = _as_text(value)
                    break
            result = store_local_photo_bytes(
                upload_key, _request_raw_body(event), content_type
            )
            return api_response(200, result)
        except ValueError as exc:
            return api_response(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return api_response(
                500, {"error": "Failed to store photo", "detail": str(exc)}
            )

    # Photo binary download (GET /api/photos/{id}/content).
    photo_content_id = _photo_content_id_from_path(normalized)
    if photo_content_id is not None and method == "GET":
        try:
            data, content_type, file_name = read_photo_content(photo_content_id)
            return binary_api_response(
                200, data, content_type=content_type, file_name=file_name
            )
        except LookupError as exc:
            return api_response(404, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return api_response(
                500, {"error": "Failed to load photo content", "detail": str(exc)}
            )

    # Multipart photo upload (POST /api/photos with multipart/form-data).
    content_type = _header_content_type(headers)
    if (
        method == "POST"
        and (normalized.endswith("/api/photos") or normalized == "/photos")
        and is_multipart_content_type(content_type)
    ):
        try:
            fields, files = parse_multipart_form(
                _request_raw_body(event), content_type
            )
            status, payload = handle_photo_multipart_create(fields, files)
            return api_response(status, payload)
        except ValueError as exc:
            return api_response(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return api_response(
                500, {"error": "Failed to parse multipart upload", "detail": str(exc)}
            )

    try:
        body = _request_body(event)
    except json.JSONDecodeError:
        return api_response(400, {"error": "Invalid JSON body"})
    status, payload = route_request(
        method, path, params, body, headers=headers
    )
    return api_response(status, payload)



