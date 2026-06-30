from fastapi import FastAPI, Depends, Header, HTTPException
from sqlalchemy.orm import Session
from .database import engine, Base, get_db
from .schemas import CreateApprovalRequest, ApprovePayload, RejectPayload, CancelPayload, ApprovalResponse
from .dependencies import CurrentUser, get_current_user, require_permission
from .services import ApprovalService
from .models import RequestStatus

Base.metadata.create_all(bind=engine)
app = FastAPI(title="Approval Service")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute("SELECT 1")
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=503, detail="Database not ready")

@app.post("/api/v1/workspaces/{workspace_id}/approval-requests", response_model=ApprovalResponse)
def create_request(
    workspace_id: str,
    payload: CreateApprovalRequest,
    idempotency_key: str = Header(None, alias="Idempotency-Key"),
    user: CurrentUser = Depends(require_permission("approval:create")),
    db: Session = Depends(get_db)
):
    if workspace_id != user.workspace_id:
        raise HTTPException(status_code=403, detail="Workspace mismatch")
    return ApprovalService(db, user).create_request(payload, idempotency_key)

@app.get("/api/v1/workspaces/{workspace_id}/approval-requests")
def list_requests(
    workspace_id: str,
    user: CurrentUser = Depends(require_permission("approval:read")),
    db: Session = Depends(get_db)
):
    if workspace_id != user.workspace_id:
        raise HTTPException(status_code=403, detail="Workspace mismatch")
    return ApprovalService(db, user).get_requests()

@app.get("/api/v1/workspaces/{workspace_id}/approval-requests/{request_id}")
def get_request(
    workspace_id: str,
    request_id: str,
    user: CurrentUser = Depends(require_permission("approval:read")),
    db: Session = Depends(get_db)
):
    if workspace_id != user.workspace_id:
        raise HTTPException(status_code=403, detail="Workspace mismatch")
    return ApprovalService(db, user).get_request(request_id)

@app.post("/api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/approve")
def approve(
    workspace_id: str, request_id: str, payload: ApprovePayload,
    user: CurrentUser = Depends(require_permission("approval:decide")),
    db: Session = Depends(get_db)
):
    if workspace_id != user.workspace_id:
        raise HTTPException(status_code=403, detail="Workspace mismatch")
    return ApprovalService(db, user).change_status(request_id, RequestStatus.APPROVED, "approved", payload.model_dump())

@app.post("/api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/reject")
def reject(
    workspace_id: str, request_id: str, payload: RejectPayload,
    user: CurrentUser = Depends(require_permission("approval:decide")),
    db: Session = Depends(get_db)
):
    return ApprovalService(db, user).change_status(request_id, RequestStatus.REJECTED, "rejected", payload.model_dump())

@app.post("/api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/cancel")
def cancel(
    workspace_id: str, request_id: str, payload: CancelPayload,
    user: CurrentUser = Depends(require_permission("approval:cancel")),
    db: Session = Depends(get_db)
):
    return ApprovalService(db, user).change_status(request_id, RequestStatus.CANCELLED, "cancelled", payload.model_dump())