from sqlalchemy.orm import Session
from fastapi import HTTPException
from .models import ApprovalRequest, RequestStatus, AuditLog, OutboxEvent
from .schemas import CreateApprovalRequest
from .dependencies import CurrentUser

class ApprovalService:
    def __init__(self, db: Session, user: CurrentUser):
        self.db = db
        self.user = user

    def create_request(self, payload: CreateApprovalRequest, idempotency_key: str = None):
        if idempotency_key:
            existing = self.db.query(ApprovalRequest).filter_by(
                idempotency_key=idempotency_key, 
                workspace_id=self.user.workspace_id
            ).first()
            if existing:
                return existing

        req = ApprovalRequest(
            workspace_id=self.user.workspace_id,
            source_type=payload.sourceType,
            source_id=payload.sourceId,
            title=payload.title,
            description=payload.description,
            reviewer_user_ids=",".join(payload.reviewerUserIds),
            idempotency_key=idempotency_key
        )
        self.db.add(req)
        self.db.flush()  # <--- ИСПРАВЛЕНА ОШИБКА БД!
        self._record_audit(req.id, "created", {"payload": payload.model_dump()})
        self.db.commit()
        self.db.refresh(req)
        return req

    def get_requests(self):
        return self.db.query(ApprovalRequest).filter_by(workspace_id=self.user.workspace_id).all()

    def get_request(self, request_id: str):
        req = self.db.query(ApprovalRequest).filter_by(
            id=request_id, workspace_id=self.user.workspace_id
        ).first()
        if not req:
            raise HTTPException(status_code=404, detail="Request not found")
        return req

    def change_status(self, request_id: str, new_status: RequestStatus, action: str, payload_data: dict):
        req = self.get_request(request_id)
        if req.status != RequestStatus.PENDING:
            raise HTTPException(status_code=400, detail=f"Request is already in final state: {req.status}")

        req.status = new_status
        self._record_audit(req.id, action, payload_data)
        
        event = OutboxEvent(
            event_type=f"ApprovalRequest{new_status.value.capitalize()}",
            payload={"request_id": req.id, "workspace_id": req.workspace_id, "data": payload_data}
        )
        self.db.add(event)
        self.db.commit()
        self.db.refresh(req)
        return req

    def _record_audit(self, request_id: str, action: str, payload: dict):
        audit = AuditLog(request_id=request_id, user_id=self.user.user_id, action=action, payload=payload)
        self.db.add(audit)