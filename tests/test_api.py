import json
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def get_auth_header(permissions):
    data = {"user_id": "usr_1", "workspace_id": "ws_123", "permissions": permissions}
    return {"X-Mock-Auth": json.dumps(data)}

def test_health():
    response = client.get("/health")
    assert response.status_code == 200

def test_create_and_approve_flow():
    headers = get_auth_header(["approval:create", "approval:decide", "approval:read"])
    
    payload = {
        "sourceType": "publication",
        "sourceId": "pub_123",
        "title": "Test draft",
        "reviewerUserIds": ["usr_1"]
    }
    resp = client.post("/api/v1/workspaces/ws_123/approval-requests", json=payload, headers=headers)
    assert resp.status_code == 200
    req_id = resp.json()["id"]

    resp_approve = client.post(
        f"/api/v1/workspaces/ws_123/approval-requests/{req_id}/approve",
        json={"comment": "Looks good"},
        headers=headers
    )
    assert resp_approve.status_code == 200
    assert resp_approve.json()["status"] == "approved"

    resp_reject = client.post(
        f"/api/v1/workspaces/ws_123/approval-requests/{req_id}/reject",
        json={"reason": "Changed my mind"},
        headers=headers
    )
    assert resp_reject.status_code == 400