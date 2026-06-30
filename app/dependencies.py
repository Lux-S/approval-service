import json
from fastapi import Header, HTTPException, Depends
from pydantic import BaseModel
from typing import List

class CurrentUser(BaseModel):
    user_id: str
    workspace_id: str
    permissions: List[str]

def get_current_user(x_mock_auth: str = Header(...)) -> CurrentUser:
    try:
        data = json.loads(x_mock_auth)
        return CurrentUser(**data)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid X-Mock-Auth header format")

def require_permission(perm: str):
    def checker(user: CurrentUser = Depends(get_current_user)):
        if perm not in user.permissions:
            raise HTTPException(status_code=403, detail=f"Missing permission: {perm}")
        return user
    return checker