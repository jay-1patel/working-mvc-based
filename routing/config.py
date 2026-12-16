import os
import re
import logging
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ROUTING_DIR = Path(__file__).resolve().parent
BACKEND_DIR = PROJECT_ROOT / "backend"
BASE_DIR = BACKEND_DIR

load_dotenv(ROUTING_DIR / ".env")


def _int_env(name: str, default: int) -> int:
    """Read an int from the environment, tolerating blank/missing values.

    os.getenv's default only kicks in when the key is ABSENT. A .env line like
    `SMTP_PORT = ` sets it to an empty string, so int() would raise ValueError
    and take down the whole app at import time.
    """
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        logging.getLogger(__name__).warning(
            "%s=%r is not an integer; using %s", name, raw, default
        )
        return default

# ── WhatsApp / send2.digital ──────────────────────────────────────────────
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN")
# Legacy env pair — unused unless SEND2_VAULT_FALLBACK=true.
# Prefer admins table (Base64 username + recoverable password) or vault.
SEND2_USERNAME = os.getenv("SEND2_USERNAME")
SEND2_PASSWORD = os.getenv("SEND2_PASSWORD")
# Business numbers: tenants.waba_phone_id in DB only (no SEND2_NUMBER env).
# Credentials: vault → admins → env only when this switch is on.
SEND2_VAULT_FALLBACK = (os.getenv("SEND2_VAULT_FALLBACK") or "").strip().lower() in {
    "1", "true", "yes", "on",
}
SEND2_CREDENTIALS_API_URL = os.getenv("SEND2_CREDENTIALS_API_URL")
SEND2_CREDENTIALS_API_KEY = os.getenv("SEND2_CREDENTIALS_API_KEY")
SEND2_CREDENTIALS_API_SECRET = os.getenv("SEND2_CREDENTIALS_API_SECRET")
# Used by POST /api/auth/signup to validate username/id/password at Send2.
SEND2_LOGIN_API_URL = os.getenv("SEND2_LOGIN_API_URL")
SEND2_LOGIN_API_TIMEOUT = os.getenv("SEND2_LOGIN_API_TIMEOUT", "30")
SEND2_SESSION_MSG_URL = os.getenv("SEND2_SESSION_MSG_URL")
# Inbound-logging endpoint (AI_chatbot_API_incomingentry): records an incoming
# message on send2's side. Used by integrations/company_api.py — NOT for sends.
SEND2_INCOMING_ENTRY_URL = os.getenv(
    "SEND2_INCOMING_ENTRY_URL",
    "https://api.send2.digital/devdesk/AI_chatbot_API_incomingentry",
)
SEND2_INCOMING_URL = os.getenv("SEND2_INCOMING_URL")
SEND2_LIST_MENU_URL = os.getenv("SEND2_LIST_MENU_URL")
SEND2_QUICK_BUTTON_URL = os.getenv("SEND2_QUICK_BUTTON_URL")
SEND2_MEDIA_URL = os.getenv("SEND2_MEDIA_URL")
SEND2_TEMPLATE_URL=os.getenv("SEND2_TEMPLATE_URL")
SEND2_SESSION_SEND_URL = os.getenv(
    "SEND2_SESSION_SEND_URL",
    "https://api.send2.digital/devdesk/session-msg-send",
)
SEND2_LOCATION_URL = os.getenv(
    "SEND2_LOCATION_URL",
    "https://api.send2.digital/whatsapp/attachment/location",
)
# Optional JWT / session token required by Send2 location attachment API.
SEND2_AUTH_TOKEN = os.getenv("SEND2_AUTH_TOKEN", "")
# ── Legacy path (not the application database) ─────────────────────────────
# Application data lives in MongoDB (MONGODB_URI / MONGODB_DATABASE /
# DATABASE_BACKEND=mongodb). faq.db and ROUTING_DB_PATH are legacy: no runtime
# code should open them for tenants, products, chat, or admin data.
# Keep ROUTING_DB_PATH only when something still needs a filesystem path for
# non-DB artifacts that historically sat beside faq.db.
DB_PATH = os.getenv("ROUTING_DB_PATH") or str(PROJECT_ROOT / "faq.db")
if not os.path.isabs(DB_PATH):
    DB_PATH = str((PROJECT_ROOT / DB_PATH).resolve())
DB_PATH = os.path.normpath(DB_PATH)

# ── Embedding model ───────────────────────────────────────────────────────
_local_model_path = BACKEND_DIR / "models" / "bge-m3"
_default_embedding = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_MODEL_PATH = os.getenv("EMBEDDING_MODEL_PATH", _default_embedding)

# ── Server ports ──────────────────────────────────────────────────────────
ROUTER_PORT = _int_env("ROUTER_PORT", 9000)

# ── LLM ───────────────────────────────────────────────────────────────────
API_PROVIDER = os.getenv("API_PROVIDER", "groq").lower()
OLLAMA_API_URL = os.getenv("OLLAMA_API_URL")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL")

# Ollama inference tuning. num_gpu=99 offloads every layer to VRAM.
# On Windows CUDA crashes, set OLLAMA_NUM_GPU=0 (CPU).
OLLAMA_NUM_GPU = _int_env("OLLAMA_NUM_GPU", 0)
OLLAMA_NUM_CTX = _int_env("OLLAMA_NUM_CTX", 16384)
OLLAMA_NUM_BATCH = _int_env("OLLAMA_NUM_BATCH", 4096)
OLLAMA_NUM_THREAD = _int_env("OLLAMA_NUM_THREAD", 16)
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")

# Bifurcation-only overrides (PDF/kit staging). Prefer a small/fast local
# model so uploads do not hang 5+ minutes per chunk on weak GPU setups.
BIFURCATE_OLLAMA_MODEL = (
    os.getenv("BIFURCATE_OLLAMA_MODEL") or OLLAMA_MODEL or "qwen3:8b"
)
BIFURCATE_OLLAMA_NUM_GPU = _int_env("BIFURCATE_OLLAMA_NUM_GPU", OLLAMA_NUM_GPU)
BIFURCATE_OLLAMA_TIMEOUT = float(
    os.getenv("BIFURCATE_OLLAMA_TIMEOUT")
    or os.getenv("OLLAMA_TIMEOUT")
    or "90"
)
# Bifurcation LLM backend: ollama (default / server) | qwen | groq | mistral
# Local-only tip: set BIFURCATE_PROVIDER=qwen + QWEN_API_KEY; keep ollama on server.
BIFURCATE_PROVIDER = (
    os.getenv("BIFURCATE_PROVIDER") or os.getenv("API_PROVIDER") or "ollama"
).lower().strip()

GROQ_API_URL = os.getenv("GROQ_API_URL")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL")

MISTRAL_API_URL = os.getenv("MISTRAL_API_URL")
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY") or os.getenv("MISTRAL_API_BACKUP")
MISTRAL_MODEL = os.getenv("MISTRAL_MODEL")

# Qwen / DashScope OpenAI-compatible API (cloud). Use for local uploads when
# Windows Ollama/CUDA is too slow. Server should stay on Ollama.
# CN: https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions
# INTL: https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions
QWEN_API_URL = os.getenv(
    "QWEN_API_URL",
    "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
)
QWEN_API_KEY = os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY") or ""
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen-plus")

# ── Brand / support ───────────────────────────────────────────────────────
# Company details are owned by the tenant profile (clients/<id>/config.json ->
# published DB version), not the environment. BRAND_* env vars remain an
# optional override for profile-less deployments; when unset we read the
# default tenant's profile so the bot always speaks with its own brand.
def _profile_brand(field: str):
    try:
        from shared.tenancy import loader
        from shared.tenancy.resolver import resolve_default_tenant

        default_tenant = resolve_default_tenant()
        if not default_tenant:
            return None
        brand = loader.get_tenant_profile(default_tenant).brand
        return getattr(brand, field, None) or None
    except Exception:
        return None


BRAND_NAME = os.getenv("BRAND_NAME") or _profile_brand("name")
BRAND_TAGLINE = os.getenv("BRAND_TAGLINE") or _profile_brand("tagline")
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL") or _profile_brand("support_email")
SUPPORT_PHONE = os.getenv("SUPPORT_PHONE") or _profile_brand("support_phone")
BRAND_WEBSITE = os.getenv("BRAND_WEBSITE") or _profile_brand("website")
SIGNATURE = os.getenv("SIGNATURE") or _profile_brand("signature")

# ── Bot messaging defaults ────────────────────────────────────────────────
BUSINESS_NAME = BRAND_NAME or "Chatbot"
BOT_NAME = os.getenv("BOT_NAME", BUSINESS_NAME)
WELCOME_MESSAGE = os.getenv("WELCOME_MESSAGE", f"Welcome to {BUSINESS_NAME}! How can I help you today?")
MENU_HEADER = os.getenv("MENU_HEADER", BUSINESS_NAME)
MENU_BODY = os.getenv("MENU_BODY", "What would you like help with?")
MENU_FOOTER = os.getenv("MENU_FOOTER", "Or type your question directly")
TEMPLATE_PREFIX = os.getenv("TEMPLATE_PREFIX", (BUSINESS_NAME or "").replace(" ", "_"))

# ── Auth / admin ──────────────────────────────────────────────────────────
ADMIN_SECRET_KEY = os.getenv("ADMIN_SECRET_KEY")
ADMIN_JWT_SECRET = os.getenv("ADMIN_JWT_SECRET")
ADMIN_JWT_EXPIRY_HOURS = _int_env("ADMIN_JWT_EXPIRY_HOURS", 24)
ADMIN_TOKEN_TTL_HOURS = _int_env("ADMIN_TOKEN_TTL_HOURS", 168)
ADMIN_RECOVERY_KEY = os.getenv("ADMIN_RECOVERY_KEY")
OTP_EXPIRY_MINUTES = _int_env("OTP_EXPIRY_MINUTES", 10)

# ── Storage / uploads ─────────────────────────────────────────────────────
# Single source of truth for ALL runtime uploads (D5): the UPLOAD_DIR env
# var wins; the repo tree is only the fallback default.
UPLOAD_DIR = os.getenv("UPLOAD_DIR") or str(BACKEND_DIR / "uploaded_files")
# Legacy unused key (kept so old .env files do not break). PDFs + photos are
# served only via PUBLIC_BASE_URL — never imghippo/catbox.
IMGHIPPO_API_KEY = os.getenv("IMGHIPPO_API_KEY") or ""

# ── Email / SMTP (for OTP delivery) ──────────────────────────────────────
# SECURITY FIX: All SMTP credentials loaded from environment variables
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = _int_env("SMTP_PORT", 587)
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", "")

# ── Routing-specific ──────────────────────────────────────────────────────
SEND_MEDIA = os.getenv("SEND_MEDIA", "false").lower() == "true"
CATALOG_DELIVERY_MODE = os.getenv("CATALOG_DELIVERY_MODE", "pdf").lower().strip()

CATALOGUE_PDF_URL = os.getenv("CATALOGUE_PDF_URL", "")
CATALOGUE_PDF_FILENAME = os.getenv("CATALOGUE_PDF_FILENAME", "Product Brochure.pdf")

CATALOGUE_BUTTON_ID = os.getenv("CATALOGUE_BUTTON_ID", "new_arrival")
CATALOGUE_BUTTON_TITLE = os.getenv("CATALOGUE_BUTTON_TITLE", "New Releases")
CATALOGUE_BODY_TEXT = os.getenv("CATALOGUE_BODY_TEXT", "Choose an option:")

# ── Tunnel / public URL (Cloudflare) ─────────────────────────────────────
# Single knob for WhatsApp PDFs + photos. Set in routing/.env only, e.g.
#   PUBLIC_BASE_URL=https://xxxx.trycloudflare.com
# When the tunnel URL changes, update that line and restart the backend.
# IMAGE_BASE_URL is an optional legacy alias; if blank, it mirrors PUBLIC_BASE_URL.
PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL") or os.getenv("IMAGE_BASE_URL") or ""
).strip().rstrip("/")
IMAGE_BASE_URL = PUBLIC_BASE_URL
HKDEK_WEBHOOK_URL = os.getenv("HKDEK_WEBHOOK_URL")

# When API hosts do not share UPLOAD_DIR disks (e.g. 172.16.16.114 vs
# 10.100.100.43 behind leewaybook.in), push chat attachments to peer bases
# so PUBLIC_BASE_URL can fetch them for Send2/WhatsApp.
CHAT_ATTACH_MIRROR_BASES = [
    b.strip().rstrip("/")
    for b in (os.getenv("CHAT_ATTACH_MIRROR_BASES") or "http://10.100.100.43:9000").split(",")
    if b.strip()
]
CHAT_ATTACH_MIRROR_TOKEN = os.getenv("CHAT_ATTACH_MIRROR_TOKEN") or ""

# ── Logging ───────────────────────────────────────────────────────────────
logger = logging.getLogger(f"{BOT_NAME}_bot")

def detect_tunnel_url() -> str:
    """Diagnostic only — never overrides routing/.env PUBLIC_BASE_URL.

    Media hosting always uses PUBLIC_BASE_URL from .env. This helper only
    warns when a cloudflared log shows a different trycloudflare.com URL.
    """
    if not PUBLIC_BASE_URL:
        logger.warning(
            "PUBLIC_BASE_URL is empty — set your Cloudflare HTTPS origin in routing/.env"
        )
    log_patterns = ["*_cf_err*.log", "*_cf_out*.log", "*cloudflared*.log", "*cf*.log"]
    tunnel_pattern = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

    for pattern in log_patterns:
        for log_file in BACKEND_DIR.glob(pattern):
            try:
                content = log_file.read_text(encoding="utf8", errors="ignore")
                matches = tunnel_pattern.findall(content)
                if matches:
                    latest = matches[-1]
                    if latest.rstrip("/") != PUBLIC_BASE_URL:
                        logger.warning(
                            "Cloudflare log has %s but .env PUBLIC_BASE_URL=%s "
                            "(update .env and restart — logs do not override)",
                            latest,
                            PUBLIC_BASE_URL or "(empty)",
                        )
                    return ""
            except Exception as e:
                logger.debug(f"Could not read {log_file}: {e}")
    return ""
