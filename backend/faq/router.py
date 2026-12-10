from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Optional
from .service import handle_faq_query, build_index, faq_index
from routes.auth import get_current_admin, require_super_admin, scoped_tenant_id

faq_router = APIRouter(prefix="/faq", tags=["faq"])


class FAQRequest(BaseModel):
    """Request model for FAQ queries"""
    message: str = Field(..., description="Your question for the FAQ bot", min_length=1)
    session_id: Optional[str] = Field(None, description="Optional session identifier")
    tenant_id: Optional[str] = Field(
        None,
        description="Super_admin may set this; tenant sessions always use their bound tenant",
    )


class FAQResponse(BaseModel):
    """Response model for FAQ answers"""
    answer: str
    confidence: Optional[float] = None
    source: Optional[str] = None
    next_actions: Optional[list] = None


def _faq_tenant_for_admin(admin: dict, requested: str | None) -> str:
    scoped = scoped_tenant_id(admin)
    if scoped is not None:
        return scoped
    tid = str(requested or "").strip()
    if tid:
        return tid
    raise HTTPException(
        status_code=400,
        detail="tenant_id is required for super_admin FAQ asks",
    )


@faq_router.post("/ask", response_model=FAQResponse)
async def ask(
    request: FAQRequest,
    current_admin: dict = Depends(get_current_admin),
):
    """Ask a question and get an answer from the FAQ bot (authenticated)."""
    tid = _faq_tenant_for_admin(current_admin, request.tenant_id)
    payload = {"message": request.message, "tenant_id": tid}
    result = await handle_faq_query(payload)
    return result


@faq_router.post("/admin/rebuild")
async def rebuild(current_admin: dict = Depends(require_super_admin)):
    # build_index is synchronous and returns a dict. Awaiting it raises TypeError.
    return build_index()


@faq_router.post("/faq-answer")
async def faq_answer(
    request: Request,
    current_admin: dict = Depends(get_current_admin),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON object required")
    tid = _faq_tenant_for_admin(current_admin, body.get("tenant_id"))
    body = {**body, "tenant_id": tid}
    return await handle_faq_query(body)


@faq_router.get("/")
def root(current_admin: dict = Depends(get_current_admin)):
    return {
        "status": "FAQ Bot running",
        "vectors": faq_index.index.ntotal if faq_index.is_built else 0,
    }
