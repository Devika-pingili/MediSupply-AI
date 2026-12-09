from fastapi import Header, HTTPException

ROLES = {"ADMIN", "FACILITY_MANAGER", "PROCUREMENT_OFFICER", "INVENTORY_OFFICER"}


def current_actor(
    x_demo_user: str = Header(default="demo-officer"),
    x_demo_role: str = Header(default="INVENTORY_OFFICER"),
):
    # Demo identity headers are intentionally labelled; production must replace with signed sessions/JWT.
    username = (x_demo_user or "").strip()
    if not username or len(username) > 64:
        raise HTTPException(400, "Invalid demo username")
    role = (x_demo_role or "").strip().upper()
    if role not in ROLES:
        raise HTTPException(403, "Unknown demo role")
    return {"username": username, "role": role}


def require(actor, *roles):
    if actor["role"] not in roles:
        raise HTTPException(403, "Your role cannot perform this action")
