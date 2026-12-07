"""Storage contract for inactive DHW alarm drafts; no notification or hardware actions."""
from decimal import Decimal
from datetime import datetime,timezone
from uuid import uuid4

def save_inactive_draft(table, settings, owner_id, user_id, validation):
    if validation or not owner_id or not user_id:
        raise ValueError("validated owner and user required")
    def convert(value):
        if isinstance(value,float):
            return Decimal(str(value))
        if isinstance(value,list):
            return [convert(v) for v in value]
        if isinstance(value,dict):
            return {k:convert(v) for k,v in value.items()}
        return value
    draft_id=str(uuid4())
    item={"OwnerID":owner_id,"DraftID":draft_id,"CreatedBy":user_id,
          "CreatedAt":datetime.now(timezone.utc).isoformat(),
          "Settings":convert(settings),"Status":"Inactive",
          "RecipientOwnershipVerified":False,"NotificationsEnabled":False}
    table.put_item(Item=item,ConditionExpression="attribute_not_exists(OwnerID) AND attribute_not_exists(DraftID)")
    return {"draftId":draft_id,"saved":True,"activated":False}
