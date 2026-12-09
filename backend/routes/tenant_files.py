"""Tenant-scoped file management.

The global ``/api/admin/files`` routes serve a single-tenant deployment. This
router is the tenant-owned path the console uses: every file row carries the
tenant that uploaded it, so a tenant console lists only its own knowledge base,
FAQ and catalogue files.

    GET    /api/admin/tenants/{tenant_id}/files
    POST   /api/admin/tenants/{tenant_id}/files/upload
    GET    /api/admin/tenants/{tenant_id}/files/{filename}/preview
    GET    /api/admin/tenants/{tenant_id}/files/{filename}/download
    DELETE /api/admin/tenants/{tenant_id}/files/{filename}

Uploads share ``admin.run_upload`` with the global path, so extraction and index
rebuilding exist once; the tenant id is threaded into every stored row and chunk.
"""

import logging
import os

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from database import (
    delete_admin_file,
    delete_file_chunks,
    delete_knowledge_base_file,
    get_admin_file,
    list_admin_files,
    list_unanswered_queries,
    resolve_unanswered_query,
    get_knowledge_gaps_summary,
    add_faq_from_gap,
)
from routes.admin import (
    SUPPORTED,
    UPLOAD_DIR,
    _find_uploaded_file,
    _guess_media_type,
    run_upload,
)
from routes.auth import (
    authorize_tenant_access,
    ensure_super_admin_view_only,
    get_current_admin,
    get_tenant_principal,
    has_permission,
    require_tenant_access,
    security,
    session_tenant_id,
)

logger = logging.getLogger("tenant_files")
router = APIRouter(prefix="/api/admin/tenants/{tenant_id}", tags=["tenant-files"])
flat_router = APIRouter(prefix="/api/admin/tenants", tags=["tenant-files"])


class FilesListRequest(BaseModel):
    module: str | None = None
    search: str | None = None


class FileUploadRequest(BaseModel):
    filename: str
    content: str
    module: str = "faq"
    url: str | None = None
    media_type: str | None = None


class FilesBifurcateRequest(BaseModel):
    filenames: list[str] | None = None
    auto_publish: bool = False


class FilePreviewRequest(BaseModel):
    filename: str


class FileDownloadRequest(BaseModel):
    filename: str


class FileDeleteRequest(BaseModel):
    filename: str


class KnowledgeGapsRequest(BaseModel):
    resolved: bool = False
    limit: int = 50


class KnowledgeGapResolveRequest(BaseModel):
    gap_id: int
    notes: str | None = None


class KnowledgeGapCreateFaqRequest(BaseModel):
    gap_id: int
    question: str
    answer: str


def _require(perm: str):
    """Admin (or the tenant's own token) with ``perm`` may proceed."""

    def dependency(
        request: Request,
        tenant_id: str,
        principal: dict = Depends(require_tenant_access()),
        credentials: HTTPAuthorizationCredentials = Depends(security),
    ) -> dict:
        if principal.get("type") == "tenant":
            return principal
        admin = get_current_admin(request, credentials)
        # Super admins are view-only inside tenants (decided rule): reads
        # pass, tenant-data writes are refused even though the role holds
        # every permission switch.
        ensure_super_admin_view_only(admin, request.method, request.url.path)
        if not has_permission(admin, perm):
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to perform this action",
            )
        return principal

    return dependency


def _flat_require(request: Request, credentials, perm: str) -> tuple[dict, str]:
    tenant_id = session_tenant_id(request=request)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    if principal.get("type") == "tenant":
        return principal, tenant_id
    admin = get_current_admin(request, credentials)
    if not has_permission(admin, perm):
        raise HTTPException(status_code=403, detail="You do not have permission to perform this action")
    return principal, tenant_id



def _resolve_tenant_db_id(tenant_id: str):
    """Convert a slug like 'dlf' to the numeric DB id (e.g. 11) that
    list_admin_files / get_admin_file use for querying.
    Falls back to the original value if not found (numeric strings still work).
    """
    try:
        from shared.tenancy import store
        rec = store.get_tenant(tenant_id)
        if rec and rec.get("id") is not None:
            return rec["id"]
    except Exception:
        # deliberate: fall back to the original value (numeric strings
        # still work as DB ids).
        logger.debug("TENANT_DB_ID_RESOLVE_SKIPPED | tenant=%s — using original value", tenant_id, exc_info=True)
    # Already numeric?
    if str(tenant_id).isdigit():
        return int(tenant_id)
    return tenant_id


def _resolve_uploader(
    request: Request,
    principal: dict,
    credentials: HTTPAuthorizationCredentials,
) -> dict:
    """The admin dict ``run_upload`` checks upload permissions against.

    A tenant token is, by construction, authorized for its own tenant, so it is
    represented as a super admin of that tenant. That stand-in exists ONLY
    for tenant tokens: a real super-admin caller is view-only inside tenants
    (decided rule) and is refused here instead of being lent the tenant's
    upload rights.
    """
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(principal)
    except Exception:
        # deliberate: audit attribution is best-effort here — the upload
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | uploader resolution continues", exc_info=True)
    if principal.get("type") == "tenant":
        return {
            "id": None,
            "type": "tenant_token",
            "token_id": principal.get("token_id"),
            "label": principal.get("label") or "tenant",
            "username": principal.get("label") or "tenant",
            "role": "super_admin",
            "tenant_id": principal.get("tenant_id"),
            "permissions": {},
        }
    admin = get_current_admin(request, credentials)
    ensure_super_admin_view_only(admin, request.method, request.url.path)
    return admin


@flat_router.post("/files")
def list_tenant_files(
    body: FilesListRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    tenant_id = session_tenant_id(request=request)
    module, search = body.module, body.search
    principal, tenant_id = _flat_require(request, credentials, "view_files")
    db_tenant_id = _resolve_tenant_db_id(tenant_id)
    files = list_admin_files(tenant_id=db_tenant_id)
    if module:
        files = [f for f in files if f.get("module") == module]
    if search:
        needle = search.lower()
        files = [f for f in files if needle in (f.get("name") or "").lower()]
    return {"files": files}


@flat_router.post("/files/upload")
async def upload_tenant_file(
    request: Request,
    body: FileUploadRequest,
    background_tasks: BackgroundTasks,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    tenant_id = session_tenant_id(request=request)
    module, url, media_type = body.module, body.url, body.media_type
    principal = authorize_tenant_access(request, tenant_id, credentials)
    uploader = _resolve_uploader(request, principal, credentials)
    return await run_upload(request, module, url, media_type, uploader, tenant_id=tenant_id, background_tasks=background_tasks)


@router.post("/files/auto-bifurcate")
async def auto_bifurcate_tenant_files(
    request: Request,
    tenant_id: str,
    auto_publish: bool = Query(False),
    principal: dict = Depends(require_tenant_access()),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Auto-bifurcate and configure uploaded client documents into their proper places.

    Accepts multi-file payloads (JSON base64 or multipart) of PDFs, Word files,
    spreadsheets, and text. Extracted data is automatically parsed, classified,
    and configured into:
      1. Brand Profile & Hours -> clients/{tenant_id}/config.json & TenantProfile
      2. WhatsApp Interactive Menu -> MenuButtons (<=24 title, <=72 desc)
      3. Conversational Intents & Flows -> IntentSpec
      4. Products & Catalog -> SQLite products table (staged unless auto_publish)
      5. Knowledge Base & FAQs -> Markdown files, Chunks, Vector RAG Index

    Defaults to ``auto_publish=False`` so offerings stay inactive until reviewed.
    """
    import base64
    uploader = _resolve_uploader(request, principal, credentials)
    content_type = request.headers.get("content-type", "")
    files_payload = []

    if "application/json" in content_type:
        body = await request.json()
        if "files" in body and isinstance(body["files"], list):
            files_payload = body["files"]
        elif "filename" in body and "content" in body:
            files_payload = [body]
        auto_publish = body.get("auto_publish", auto_publish)
    elif "multipart/form-data" in content_type:
        form = await request.form()
        uploaded_files = form.getlist("files") or ([form.get("file")] if form.get("file") else [])
        for uf in uploaded_files:
            if uf and hasattr(uf, "read"):
                fname = uf.filename or "uploaded_doc"
                raw = await uf.read()
                files_payload.append({
                    "filename": fname,
                    "content": base64.b64encode(raw).decode("ascii"),
                    "media_type": getattr(uf, "content_type", None),
                })
    else:
        raise HTTPException(status_code=400, detail="Unsupported content type")

    if not files_payload:
        raise HTTPException(status_code=400, detail="No files provided for auto-bifurcation")

    try:
        from services.auto_bifurcator import AutoBifurcator
    except ImportError:
        from backend.services.auto_bifurcator import AutoBifurcator

    bifurcator = AutoBifurcator(tenant_id=tenant_id, actor=uploader)
    try:
        # Heavy OCR + multi-pass LLM — never run on the event loop or port 9000 hangs.
        result = await run_in_threadpool(
            bifurcator.process_files,
            files_payload,
            auto_publish,
            menu_merge_mode="append",
        )
        return result
    except Exception as exc:
        logger.error("Auto-bifurcation failed for tenant %s: %s", tenant_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Auto-bifurcation failed: {exc}")


@flat_router.post("/files/auto-bifurcate")
async def auto_bifurcate_session_files(
    request: Request,
    auto_publish: bool = Query(False),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Session-scoped auto-bifurcation.

    Resolve the tenant from username/session_id, so callers do not need to
    provide a tenant_id in the URL. Reuse the tenant-scoped implementation so
    both entry points have identical extraction and publishing behavior.
    """
    principal, tenant_id = _flat_require(request, credentials, "upload_kb")
    return await auto_bifurcate_tenant_files(
        request=request,
        tenant_id=tenant_id,
        auto_publish=auto_publish,
        principal=principal,
        credentials=credentials,
    )


@flat_router.post("/files/bifurcate-existing")
async def auto_bifurcate_existing_files(
    request: Request,
    body: FilesBifurcateRequest,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Run auto-bifurcation on files already uploaded to this tenant's library."""
    import base64
    tenant_id = session_tenant_id(request=request)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    uploader = _resolve_uploader(request, principal, credentials)
    target_filenames = body.filenames  # None means all files for tenant
    auto_publish = body.auto_publish

    # Resolve slug → numeric DB id so list_admin_files can find the rows
    db_tenant_id = _resolve_tenant_db_id(tenant_id)
    tenant_files = list_admin_files(tenant_id=db_tenant_id)
    if target_filenames:
        target_set = set(target_filenames)
        tenant_files = [f for f in tenant_files if f.get("name") in target_set]

    if not tenant_files:
        raise HTTPException(status_code=404, detail=f"No uploaded files found for tenant '{tenant_id}' (db_id={db_tenant_id})")

    files_payload = []
    missing = []
    for tf in tenant_files:
        fname = tf.get("name")
        fpath = _find_uploaded_file(fname)
        if fpath and os.path.exists(fpath):
            with open(fpath, "rb") as disk_f:
                raw_bytes = disk_f.read()
                files_payload.append({
                    "filename": fname,
                    "content": base64.b64encode(raw_bytes).decode("ascii"),
                    "media_type": _guess_media_type(fname),
                })

        else:
            missing.append(fname)
            logger.warning("File '%s' not found on disk (tenant=%s)", fname, tenant_id)

    if not files_payload:
        all_names = [tf.get("name") for tf in tenant_files]
        raise HTTPException(
            status_code=400,
            detail=f"Files are registered in the database but could not be read from disk: {all_names}. "
                   f"They may have been deleted manually from the server. Please re-upload them.",
        )

    try:
        from services.auto_bifurcator import AutoBifurcator
    except ImportError:
        from backend.services.auto_bifurcator import AutoBifurcator

    bifurcator = AutoBifurcator(tenant_id=tenant_id, actor=uploader)
    try:
        result = await run_in_threadpool(
            bifurcator.process_files,
            files_payload,
            auto_publish,
            menu_merge_mode="append",
        )
        return result
    except Exception as exc:
        logger.error("Auto-bifurcation on existing files failed for tenant %s: %s", tenant_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Auto-bifurcation failed: {exc}")



@flat_router.post("/files/preview")
def preview_tenant_file(
    body: FilePreviewRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    tenant_id = session_tenant_id(request=request)
    filename = body.filename
    principal, tenant_id = _flat_require(request, credentials, "view_files")
    db_tenant_id = _resolve_tenant_db_id(tenant_id)
    # The metadata row is the tenancy check: a filename that exists on disk but
    # belongs to another tenant must not be readable through this path.
    if not get_admin_file(filename, tenant_id=db_tenant_id):
        raise HTTPException(status_code=404, detail="File not found for this tenant")
    filepath = _find_uploaded_file(filename)
    if not filepath:
        raise HTTPException(status_code=404, detail="File not found on disk")
    media_type = _guess_media_type(filename)
    return FileResponse(
        filepath,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@flat_router.post("/files/download")
def download_tenant_file(
    body: FileDownloadRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    tenant_id = session_tenant_id(request=request)
    filename = body.filename
    principal, tenant_id = _flat_require(request, credentials, "view_files")
    db_tenant_id = _resolve_tenant_db_id(tenant_id)
    if not get_admin_file(filename, tenant_id=db_tenant_id):
        raise HTTPException(status_code=404, detail="File not found for this tenant")
    filepath = _find_uploaded_file(filename)
    if not filepath:
        raise HTTPException(status_code=404, detail="File not found on disk")
    media_type = _guess_media_type(filename)
    return FileResponse(
        filepath,
        filename=filename,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@flat_router.post("/files/delete")
def delete_tenant_file(
    body: FileDeleteRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    tenant_id = session_tenant_id(request=request)
    filename = body.filename
    principal, tenant_id = _flat_require(request, credentials, "delete_files")
    db_tenant_id = _resolve_tenant_db_id(tenant_id)
    if not get_admin_file(filename, tenant_id=db_tenant_id):
        raise HTTPException(status_code=404, detail="File not found for this tenant")
    actor = {
        **principal,
        "username": principal.get("username") or principal.get("label") or "tenant",
        "tenant_id": tenant_id,
    }
    deleted_faq = delete_file_chunks(filename, tenant_id=db_tenant_id)
    deleted_kb = delete_knowledge_base_file(filename, tenant_id=db_tenant_id)
    delete_admin_file(filename, tenant_id=db_tenant_id, actor=actor)
    filepath = _find_uploaded_file(filename)
    if filepath:
        try:
            os.remove(filepath)
        except OSError:
            # deliberate: the DB records are already deleted; a file that
            # cannot be removed (already gone/locked) is only logged.
            logger.debug("FILE_DELETE_CLEANUP_SKIPPED | path=%s", filepath, exc_info=True)
    logger.info(
        "TENANT_FILE_DELETED | tenant=%s | %s (faq=%s, kb=%s)",
        tenant_id, filename, deleted_faq, deleted_kb,
    )
    return {
        "status": "ok",
        "filename": filename,
        "deleted_faq": deleted_faq,
        "deleted_kb": deleted_kb,
    }


@router.post("/files/image")
async def upload_tenant_image(
    tenant_id: str,
    file: UploadFile = File(...),
    principal: dict = Depends(require_tenant_access()),
):
    """Upload an image and return its public URL (tenant-scoped wrapper).

    Used by the record form's Image column. The returned backend URL is what
    the record stores.
    """
    try:
        from services.image_upload import _upload_to_imghippo
    except ImportError:
        from backend.services.image_upload import _upload_to_imghippo

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="The upload is empty.")
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Images must be under 15 MB.")
    url = _upload_to_imghippo(content, file.filename or "image")
    if not url:
        raise HTTPException(
            status_code=502,
            detail="Image hosting failed - check PUBLIC_BASE_URL and UPLOAD_DIR.",
        )
    try:
        from database import record_admin_audit_event
        from db.core import use_mongodb

        actor = {
            **principal,
            "username": principal.get("username") or principal.get("label") or "tenant",
            "tenant_id": tenant_id,
        }
        audit = dict(
            action="file_uploaded",
            actor=actor,
            resource_type="file",
            resource_id=file.filename or "image",
            tenant_id=tenant_id,
            details={
                "file_name": os.path.basename(file.filename or "image"),
                "file_ext": os.path.splitext(file.filename or "")[1].lower().lstrip("."),
                "module": "record_image",
                "file_size": len(content),
                "hosted": True,
            },
        )
        if use_mongodb():
            record_admin_audit_event(None, **audit)
        else:
            from database import get_db_context

            with get_db_context() as conn:
                record_admin_audit_event(conn, **audit)
    except Exception as exc:
        logger.error("Could not audit tenant image upload: %s", exc)
    logger.info("TENANT_IMAGE_UPLOADED | tenant=%s | name=%s | bytes=%s", tenant_id, file.filename, len(content))
    return {"url": url, "name": file.filename, "size": len(content)}


# ── Knowledge Gap Analytics & 1-Click FAQ Generation ────────────────────────

@flat_router.post("/knowledge-gaps")
def get_tenant_knowledge_gaps(
    body: KnowledgeGapsRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Retrieve unanswered customer queries and knowledge gap analytics for this tenant."""
    tenant_id = session_tenant_id(request=request)
    resolved, limit = body.resolved, body.limit
    principal = authorize_tenant_access(request, tenant_id, credentials)
    gaps = list_unanswered_queries(tenant_id=tenant_id, resolved=resolved, limit=limit)
    summary = get_knowledge_gaps_summary(tenant_id=tenant_id)
    return {"gaps": gaps, "summary": summary}


@flat_router.post("/knowledge-gaps/resolve")
async def resolve_tenant_knowledge_gap(
    request: Request,
    body: KnowledgeGapResolveRequest,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Mark a knowledge gap as resolved without creating a FAQ."""
    tenant_id = session_tenant_id(request=request)
    gap_id = body.gap_id
    principal = authorize_tenant_access(request, tenant_id, credentials)
    uploader = _resolve_uploader(request, principal, credentials)
    notes = body.notes or ""
    ok = resolve_unanswered_query(
        gap_id=gap_id,
        tenant_id=tenant_id,
        resolved_by=uploader.get("label") or uploader.get("username") or "admin",
        notes=notes,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Knowledge gap not found")
    return {"status": "ok", "gap_id": gap_id, "resolved": True}


@flat_router.post("/knowledge-gaps/create-faq")
async def create_faq_from_knowledge_gap(
    request: Request,
    body: KnowledgeGapCreateFaqRequest,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """1-Click turn an unanswered customer query into an indexed FAQ entry."""
    tenant_id = session_tenant_id(request=request)
    gap_id = body.gap_id
    principal = authorize_tenant_access(request, tenant_id, credentials)
    uploader = _resolve_uploader(request, principal, credentials)
    question = body.question.strip()
    answer = body.answer.strip()
    if not question or not answer:
        raise HTTPException(status_code=400, detail="Both question and answer are required")

    try:
        res = add_faq_from_gap(
            tenant_id=tenant_id,
            gap_id=gap_id,
            question=question,
            answer=answer,
            resolved_by=uploader.get("label") or uploader.get("username") or "admin",
        )
        logger.info("KNOWLEDGE_GAP_FAQ_CREATED | tenant=%s | gap_id=%s | question='%s'", tenant_id, gap_id, question[:40])
        return res
    except Exception as exc:
        logger.error("Failed to create FAQ from knowledge gap: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))
