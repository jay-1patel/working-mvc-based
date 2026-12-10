from fastapi import APIRouter, Depends, HTTPException, Query

from database import get_db
from db.core import use_mongodb
from routes.auth import get_current_admin, scoped_tenant_id

router = APIRouter()


@router.post("/faqs")
def get_faqs(
    tenant_id: str | None = Query(
        None,
        description="Required for super_admin; ignored for tenant-scoped sessions",
    ),
    current_admin: dict = Depends(get_current_admin),
):
    """FAQ chunks for the admin view (authenticated + tenant-scoped).

    Reads faq_dataset directly — the old services/rag.py InMemoryKB this used
    to call was a second, dead FAQ index (the live one is the hybrid FAQIndex
    in faq/service.py) and was removed in Phase 7b.
    """
    scoped = scoped_tenant_id(current_admin)
    if scoped is not None:
        tid = scoped
    else:
        tid = str(tenant_id or "").strip()
        if not tid:
            raise HTTPException(
                status_code=400,
                detail="tenant_id query param is required for super_admin FAQ listing",
            )

    if use_mongodb():
        from db.mongo import Repository

        rows = Repository("faq_dataset").find_all(
            {"tenant_id": tid},
            sort=[("id", 1)],
        )
    else:
        conn = get_db()
        try:
            rows = conn.execute(
                "SELECT * FROM faq_dataset WHERE tenant_id = ? ORDER BY id",
                (tid,),
            ).fetchall()
            rows = [dict(row) for row in rows]
        finally:
            conn.close()
    return {
        "faqs": [
            {
                "id": row["id"],
                "category": row.get("source_file"),
                "content": row.get("content"),
                "content_type": row.get("content_type"),
                "module": row.get("module"),
                "tenant_id": row.get("tenant_id"),
            }
            for row in rows
        ]
    }
