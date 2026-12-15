"""Canonical filesystem locations for the tenancy substrate.

One definition, imported everywhere. ``kb/services/multi_tenant.py`` currently
derives its own ``clients/`` path from ``routing.config.BASE_DIR``; Phase 7
absorbs that module and points it here.
"""

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# shared/tenancy/paths.py -> shared/tenancy -> shared -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
ROUTING_DIR = REPO_ROOT / "routing"
KB_DIR = REPO_ROOT / "kb"
EVAL_DIR = REPO_ROOT / "eval"


def _dir_from_env(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    if raw and str(raw).strip():
        p = Path(str(raw).strip())
        return p if p.is_absolute() else (REPO_ROOT / p).resolve()
    return default


# Optional per-tenant config packs: clients/<tenant_id>/config.json
# Knowledge / FAQ / products live in MongoDB — not under data/tenants.
CLIENTS_DIR = _dir_from_env("CLIENTS_DIR", REPO_ROOT / "clients")

# Legacy disk root (was data/tenants/<id>/knowledge/*.md). Kept as a path
# constant for purge/migrate scripts; runtime knowledge is DB-only.
BACKEND_CLIENTS_DIR = _dir_from_env(
    "BACKEND_CLIENTS_DIR", REPO_ROOT / "data" / "tenants"
)


def validate_backend_clients_dir() -> Path:
    """Startup check for the legacy disk root — optional, never required.

    Knowledge is stored in MongoDB. An empty or missing data/tenants folder
    must not block API startup.
    """
    root = BACKEND_CLIENTS_DIR
    try:
        if not root.exists():
            root.mkdir(parents=True, exist_ok=True)
            logger.info("TENANT_DATA_DIR_CREATED | path=%s (DB is source of truth)", root)
        elif any(child.is_dir() for child in root.iterdir()):
            logger.info(
                "TENANT_DATA_DIR_LEGACY | path=%s | disk packs present but unused for RAG",
                root,
            )
    except Exception as exc:
        logger.warning("TENANT_DATA_DIR_SKIPPED | path=%s | %s", root, exc)
    return root


def client_dir(tenant_id: str) -> Path:
    tid = str(tenant_id or "").strip()

    # Prefer the registered tenant slug's pack over short aliases like "l"
    # (clients/l was a second Leeway pack and mixed headers with leewaysoftech).
    try:
        from . import store
        rec = store.get_tenant(tid)
        if rec:
            slug = str(rec.get("slug") or "").strip()
            for candidate in (slug, slug.replace("-", ""), slug.replace("_", "")):
                if candidate and (CLIENTS_DIR / candidate).exists() and (
                    CLIENTS_DIR / candidate / "config.json"
                ).exists():
                    return CLIENTS_DIR / candidate
    except Exception:
        # deliberate: store lookup is one of several ways to find the
        # client dir — the remaining candidates are still tried.
        logger.debug("CLIENT_DIR_LOOKUP_SKIPPED | tid=%s", tid, exc_info=True)

    # No default/leeway tenant mapping: every tenant must resolve to its own
    # client pack (or none). Never remap onto the leewaysoftech pack.

    primary = CLIENTS_DIR / tid
    if primary.exists() and (primary / "config.json").exists():
        return primary

    return primary


def client_config_path(tenant_id: str) -> Path:
    return client_dir(tenant_id) / "config.json"


def client_knowledge_dir(tenant_id: str) -> Path:
    """Deprecated path helper — knowledge lives in MongoDB, not on disk."""
    return client_dir(tenant_id) / "knowledge"


def ensure_client_dir(tenant_id: str) -> Path:
    """Ensure clients/<id>/ exists for optional config.json packs (no knowledge/)."""
    d = client_dir(tenant_id)
    d.mkdir(parents=True, exist_ok=True)
    return d
