from pydantic import BaseModel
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
    source_type: str
    source_id: str
    title: str
    status: RequestStatus
    
    class Config:
        from_attributes = True