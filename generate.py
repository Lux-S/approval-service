import os

files = {
    "requirements.txt": """fastapi==0.104.1
uvicorn==0.24.0.post1
sqlalchemy==2.0.23
psycopg2-binary==2.9.9
pydantic==2.5.2
alembic==1.13.0
pytest==7.4.3
httpx==0.25.2""",

    "Dockerfile": """FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]""",

    "docker-compose.yml": """version: '3.8'
services:
  db:
    image: postgres:15-alpine
    environment:
      POSTGRES_USER: user
      POSTGRES_PASSWORD: password
      POSTGRES_DB: approval_db
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U user -d approval_db"]
      interval: 5s
      timeout: 5s
      retries: 5

  api:
    build: .
    ports:
      - "8000:8000"
    environment:
      DATABASE_URL: postgresql://user:password@db:5432/approval_db
    depends_on:
      db:
        condition: service_healthy""",

    "app/__init__.py": "",
    
    "app/database.py": """import os
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./local.db")
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()""",

    "app/models.py": """import enum
import uuid
from datetime import datetime
from sqlalchemy import Column, String, Enum, DateTime
import sqlalchemy.types as types
from .database import Base

class JSON_TYPE(types.TypeDecorator):
    impl = types.JSON
    cache_ok = True

class RequestStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"

class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=False, index=True)
    source_type = Column(String, nullable=False)
    source_id = Column(String, nullable=False)
    title = Column(String, nullable=False)
    description = Column(String, nullable=True)
    reviewer_user_ids = Column(String, nullable=False)
    status = Column(Enum(RequestStatus), default=RequestStatus.PENDING, nullable=False)
    idempotency_key = Column(String, unique=True, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    request_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    action = Column(String, nullable=False)
    payload = Column(JSON_TYPE, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String, nullable=False)
    payload = Column(JSON_TYPE, nullable=False)
    status = Column(String, default="pending")
    created_at = Column(DateTime, default=datetime.utcnow)""",

    "app/schemas.py": """from pydantic import BaseModel
from typing import List, Optional
from .models import RequestStatus

class CreateApprovalRequest(BaseModel):
    sourceType: str
    sourceId: str
    title: str
    description: Optional[str] = None
    reviewerUserIds: List[str]

class ApprovePayload(BaseModel):
    comment: str

class RejectPayload(BaseModel):
    reason: str

class CancelPayload(BaseModel):
    reason: str

class ApprovalResponse(BaseModel):
    id: str
    sourceType: str
    sourceId: str
    title: str
    status: RequestStatus
    
    class Config:
        from_attributes = True""",

    "app/dependencies.py": """import json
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
    return checker""",

    "app/services.py": """from sqlalchemy.orm import Session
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
        self.db.add(audit)""",

    "app/main.py": """from fastapi import FastAPI, Depends, Header, HTTPException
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
    return ApprovalService(db, user).change_status(request_id, RequestStatus.CANCELLED, "cancelled", payload.model_dump())""",

    "tests/__init__.py": "",
    
    "tests/test_api.py": """import json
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
    assert resp_reject.status_code == 400"""
}

os.makedirs("app", exist_ok=True)
os.makedirs("tests", exist_ok=True)

for file_path, content in files.items():
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)

print("✅ Ура! Проект собран!")