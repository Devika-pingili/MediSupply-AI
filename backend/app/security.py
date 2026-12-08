from fastapi import Header, HTTPException
ROLES={"ADMIN","FACILITY_MANAGER","PROCUREMENT_OFFICER","INVENTORY_OFFICER"}
def current_actor(x_demo_user: str = Header(default="demo-admin"), x_demo_role: str = Header(default="ADMIN")):
    # Demo identity headers are intentionally labelled; production must replace with signed sessions/JWT.
    role=x_demo_role.upper()
    if role not in ROLES: raise HTTPException(403,"Unknown demo role")
    return {"username":x_demo_user,"role":role}
def require(actor, *roles):
    if actor["role"] not in roles: raise HTTPException(403,"Your role cannot perform this action")
