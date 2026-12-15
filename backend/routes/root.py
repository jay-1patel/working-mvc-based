"""Root-level routes that used to be defined in the entry point.

The webhook alias, legacy chat-history, classify and forward handlers.
Bodies are unchanged from the entry point.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from routing import classify_query
from routing.message import forward_to_bot
from routes.auth import get_current_admin, scoped_tenant_id

router = APIRouter()

@router.post("/")
async def root_webhook(request: Request, background_tasks: BackgroundTasks):
    """Alias for POST /webhook — Hookdeck destinations often point at the base URL."""
    from backend.app.services.whatsapp.webhook import receive_webhook
    return await receive_webhook(request, background_tasks)

@router.post('/chat-history')
def legacy_chat_history(current_admin: dict = Depends(get_current_admin)):
    """Legacy compatibility route used by old admin panel."""
    from db.core import use_mongodb

    scope = scoped_tenant_id(current_admin)
    if use_mongodb():
        from db.mongo import Repository

        flt = {"tenant_id": scope} if scope else {}
        rows = Repository("chat_history").find(
            flt, sort=[("created_at", -1), ("id", -1)], limit=50
        )
        return {"history": [dict(row) for row in rows]}
    from database import get_db

    conn = get_db()
    try:
        if scope:
            rows = conn.execute(
                "SELECT * FROM chat_history WHERE tenant_id = ? ORDER BY created_at DESC LIMIT 50",
                (scope,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM chat_history ORDER BY created_at DESC LIMIT 50"
            ).fetchall()
        return {"history": [dict(row) for row in rows]}
    finally:
        conn.close()

@router.post("/classify")
async def classify(request: Request):
    body = await request.json()
    text = body.get("message", "")
    tenant_id = str(body.get("tenant_id") or "").strip() or None
    wa_id = str(body.get("wa_id") or "")
    return {
        "message": text,
        "type": classify_query(text, tenant_id=tenant_id, wa_id=wa_id),
    }

@router.post("/forward")
async def forward(request: Request, current_admin: dict = Depends(get_current_admin)):
    body = await request.json()
    text = body.get("message", "")
    if not str(text or "").strip():
        raise HTTPException(status_code=400, detail="message is required")
    scope = scoped_tenant_id(current_admin)
    requested = str(body.get("tenant_id") or "").strip()
    if scope and requested and requested != scope:
        raise HTTPException(status_code=403, detail=f"Admin is scoped to tenant '{scope}'")
    tenant_id = scope or requested
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id is required")
    wa_id = str(body.get("wa_id") or "")
    qtype = body.get("type") or classify_query(text, tenant_id=tenant_id, wa_id=wa_id)
    answer = await forward_to_bot(
        qtype, text, wa_id=body.get("wa_id"), tenant_id=tenant_id,
    )
    return {"type": qtype, "answer": answer}
