"""DHW draft configuration and event policy. No delivery or device side effects."""
from dataclasses import dataclass, replace
from datetime import datetime
import re
from dhw_monitoring_policy import validate_alarm, make_lease, desired_monitoring

def validate_recipients(recipients):
    if not isinstance(recipients,list) or not 1 <= len(recipients) <= 20:
        return ["recipient_count_invalid"]
    errors=[]
    seen=set()
    for r in recipients:
        if not isinstance(r,dict) or set(r)!={"channel","address","language"}:
            errors.append("recipient_format_invalid"); continue
        channel,address,lang=r["channel"],r["address"],r["language"]
        if not isinstance(address,str) or len(address)>254 or lang not in ("en","es"):
            errors.append("recipient_format_invalid"); continue
        valid=(channel=="email" and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",address)) or (channel=="sms" and re.fullmatch(r"\+[1-9][0-9]{7,14}",address))
        if not valid: errors.append("recipient_format_invalid"); continue
        key=(channel,address.lower() if channel=="email" else address)
        if key in seen: errors.append("duplicate_recipient")
        seen.add(key)
    return sorted(set(errors))

def validate_group(settings, approved_by_system):
    """Caller supplies only authorized, trusted system limits. All or nothing."""
    if not isinstance(settings,dict) or set(settings)!={"systems","low","high","delay","recipients"}:
        return {"request":["invalid_configuration"]}
    ids=settings["systems"]
    if not isinstance(ids,list) or not ids or len(ids)>100 or any(not isinstance(i,str) or not i for i in ids):
        return {"request":["invalid_system_selection"]}
    if len(set(ids))!=len(ids):
        return {"request":["duplicate_system"]}
    if any(i not in approved_by_system for i in ids):
        return {"request":["unauthorized_or_unapproved_system"]}
    errors={i:validate_alarm(settings["low"],settings["high"],settings["delay"],approved_by_system[i]) for i in ids}
    errors["recipients"]=validate_recipients(settings["recipients"])
    return {k:v for k,v in errors.items() if v}

@dataclass(frozen=True)
class AlarmEvent:
    event_id: str
    system_id: str
    opened_at: datetime
    acknowledged_at: datetime|None=None
    acknowledged_by: str|None=None
    escalated_at: datetime|None=None
    recovered_at: datetime|None=None

def transition(event, action, now, actor=None, escalation_minutes=None):
    """Pure state transition; caller must authorize, persist atomically and audit."""
    if not isinstance(now,datetime) or now.utcoffset() is None or now<event.opened_at:
        raise ValueError("invalid event time")
    if event.recovered_at is not None:
        raise ValueError("event already recovered")
    if action=="acknowledge" and actor and event.acknowledged_at is None:
        return replace(event,acknowledged_at=now,acknowledged_by=actor)
    if action=="escalate" and event.acknowledged_at is None and event.escalated_at is None:
        if type(escalation_minutes) is not int or escalation_minutes<1 or (now-event.opened_at).total_seconds()<60*escalation_minutes:
            raise ValueError("escalation not due")
        return replace(event,escalated_at=now)
    if action=="recover":
        if any(t and now<t for t in (event.acknowledged_at,event.escalated_at)):
            raise ValueError("out of order recovery")
        return replace(event,recovered_at=now)
    raise ValueError("invalid transition")

def monitoring_preview(system_id, now, duration=60, warning=10):
    lease=make_lease(system_id,now,duration,warning)
    return {"systemId":lease.system_id,"desiredIntervalMinutes":desired_monitoring(lease,now)[0],
        "warningAt":lease.warning_at.isoformat(),"expiresAt":lease.expires_at.isoformat(),
        "confirmedIntervalMinutes":None,"commandSent":False}
