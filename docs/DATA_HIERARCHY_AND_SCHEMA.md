# Data hierarchy and database schema (WhatsApp chatbot)

This document defines **how to store tenants, users, knowledge, menus, and conversations** in MongoDB for this project. It aligns with the declarative schema in `backend/db/mongo_schema.json` and with runtime code (`state_manager`, `menu_hierarchy`, `unified_retrieval`, `faq/service`).

**Canonical machine-readable schema:** `backend/db/mongo_schema.json` (76 collections).  
**Bootstrap indexes:** `scripts/bootstrap_mongodb.py`.

---

## 1. Top-level hierarchy

Every row that belongs to a brand **must** carry `tenant_id` (e.g. `spiritual`). WhatsApp users are identified by **`(tenant_id, wa_id)`**, not `wa_id` alone.

```
Platform
└── tenants                          # Registry: WABA phone → tenant_id, vertical
    └── tenant_profile_versions      # Published bot config (menu, intents, brand)
        ├── menu.buttons[]           # Home list (Melas, Yatras, …)
        ├── menu.submenus{}          # Nested lists (Char Dham → temples → topics)
        └── intents[]                # Named answers + keywords (profile / LLM evidence)

    └── Knowledge (per tenant)
        ├── knowledge_base           # PDF / doc chunks (RAG)
        ├── tenant_faq               # FAQ rows (chunk-level, hash-deduped)
        ├── cached_embeddings        # Vector index backing store
        └── admin_files              # Upload metadata → ingest pipeline

    └── Users & conversations (per tenant)
        ├── customers                # CRM profile (name, language, counts)
        ├── user_states              # FSM + context_json (menu stack, lang)
        └── chat_history             # Message/response audit trail

    └── Admin & ops
        ├── admins / privileges      # Dashboard access
        ├── audit / webhook_logs     # Compliance & debugging
        └── knowledge_gaps           # Unanswered queries (optional training queue)
```

---

## 2. Spiritual content taxonomy (mirror menu IDs)

Store and tag content using the **same keys** the menu and `faq/service.py` use. That prevents wrong-place answers during retrieval.

| Level | Example `submenu_id` / prefix | `place_key` (storage) |
|-------|------------------------------|------------------------|
| Home | — | — |
| Region | `menu_melas`, `menu_char_dham`, `menu_south_temples` | `gangasagar`, `char_dham`, `south_temples` |
| Entity | `menu_cd_gangotri`, `menu_st_meenakshi` | `cd_gangotri`, `st_meenakshi` |
| Topic button | `menu_cd_gangotri_emergency` | topic: `emergency` |

**Recommended metadata on KB uploads** (JSON in `tags` field or filename convention):

```json
{
  "tenant_id": "spiritual",
  "place_key": "cd_gangotri",
  "topic_keys": ["emergency", "travel", "darshan_arti"],
  "locale": "en",
  "source_kind": "mela_pdf | temple_pdf | faq_csv",
  "menu_button_id": "menu_cd_gangotri_emergency"
}
```

---

## 3. Collection reference (bot-critical)

### 3.1 `tenants`

**Purpose:** Route inbound WhatsApp to the correct profile.

| Field | Type | Notes |
|-------|------|--------|
| `id` / `slug` | string | e.g. `spiritual` |
| `waba_phone_id` | string | Meta phone number ID → tenant |
| `vertical` | string | e.g. `spiritual` |
| `status` | string | `active` |
| `display_name` | string | Shown in admin |

**Rule:** One WABA number per tenant for production spiritual B2C; wrong binding shows the wrong home menu (e.g. generic Trust brochure).

---

### 3.2 `tenant_profile_versions`

**Purpose:** Versioned published JSON config the bot loads at runtime.

| Field | Type | Notes |
|-------|------|--------|
| `tenant_id` | string | FK logical |
| `version` | int | Monotonic |
| `is_current` | int/bool | Exactly one current per tenant |
| `payload` | string (JSON) | Full `TenantProfile`: menu, submenus, intents, brand, features |

**Payload shape (abbreviated):**

```json
{
  "tenant_id": "spiritual",
  "vertical": "spiritual",
  "brand": { "name": "…", "support_email": "…" },
  "features": { "language_menu": true, "kb": true, "faq": true },
  "menu": {
    "body": "Choose an option:",
    "buttons": [{ "id": "menu_melas", "opens_submenu": "menu_melas" }],
    "submenus": {
      "menu_cd_gangotri": [
        { "id": "menu_cd_gangotri_emergency", "title": "Emergency Helpline" }
      ]
    }
  },
  "intents": [
    {
      "name": "cd_gangotri_emergency",
      "answer": "…",
      "keywords": ["gangotri", "helpline", "emergency"]
    }
  ]
}
```

**Publish flow:** draft → `publish_config` / `scripts/publish_spiritual_menu.py` → new version with `is_current=1`.

---

### 3.3 `knowledge_base`

**Purpose:** Chunked document text for RAG (`unified_retrieval`).

| Field | Type | Notes |
|-------|------|--------|
| `tenant_id` | string | Required scope |
| `source` | string | Filename or stable doc id |
| `title` | string | Often same as source |
| `content` | string | Joined text |
| `chunks_json` | string[] | Retrieval units |
| `tags` | string (JSON) | Place/topic metadata (see §2) |
| `embedding_blob` | binary | Optional per-row |
| `media_url` | string | Optional image from PDF |

**Rule:** Re-upload same `source` + `tenant_id` replaces rows (`replace_existing=True` in `save_knowledge_base_chunks`) to avoid duplicate/stale FAISS entries.

---

### 3.4 `tenant_faq`

**Purpose:** FAQ chunks with `content_hash` deduplication; often used for short factual rows.

| Field | Type | Notes |
|-------|------|--------|
| `tenant_id` | string | Required |
| `content` | string | Answer text |
| `content_hash` | string | Dedup key |
| `source_file` | string | Provenance |
| `category` | string | Optional grouping |

Use for helplines, dates, and tables that must not be hallucinated.

---

### 3.5 `user_states`

**Purpose:** Single source of truth for conversation + flow state (`state_manager`).

**Primary key:** `(tenant_id, wa_id)`.

| Field | Type | Notes |
|-------|------|--------|
| `state` | string | e.g. `B2C_MAIN_MENU`, checkout states |
| `context_json` | object | See §4 |
| `lang` | string | Column mirror of menu language |
| `version` | int | Optimistic locking (CAS) |
| `active_flow` | string | Profile flow name |
| `current_step` | string | Step inside flow |
| `collected` | object/string | Flow form data |
| `status` | string | `bot` \| `paused` \| `handoff` |
| `human_handover` | int | Legacy flag |

**Never** update tenant on an existing row by `wa_id` only (causes E11000 duplicate key on `(tenant_id, wa_id)`).

---

### 3.6 `customers`

**Purpose:** Per-tenant CRM record for a WhatsApp user.

**Key:** `(tenant_id, wa_id)` (see indexes in schema).

| Field | Type | Notes |
|-------|------|--------|
| `name` | string | From WhatsApp profile |
| `language` | string | Optional mirror of menu lang |
| `message_count` | int | Activity |

Populate via `touch_customer` on inbound; keep in sync with `context_json.preferred_lang` for reporting.

---

### 3.7 `chat_history`

**Purpose:** Append-only log for admin, evals, and gap detection.

| Field | Type | Notes |
|-------|------|--------|
| `tenant_id` | string | **Always set** on write |
| `wa_id` | string | User |
| `message` | string | Inbound |
| `response` | string | Outbound |
| `route` | string | e.g. `faq`, `submenu`, `intent` |

Export threads to `eval-cases.json` for regression; gaps go to `knowledge_gaps` / unanswered queries.

---

### 3.8 `admin_files`

**Purpose:** Track uploads through chunking (`status`, `chunks_count`, `module` = `kb` / `faq`).

Links Files Library UI → `save_knowledge_base_chunks` / embedding rebuild.

---

## 4. `context_json` contract (spiritual)

Stored on `user_states.context_json`. Code reads/writes these keys:

| Key | Type | Purpose |
|-----|------|---------|
| `preferred_lang` | `en` \| `hi` \| `bn` | Menu-selected reply language |
| `preferred_lang_set` | bool | Distinguish default vs chosen |
| `active_submenu_id` | string | e.g. `menu_cd_gangotri` — entity anchor for RAG |
| `submenu_stack` | string[] | Parent chain: `home` → `menu_south_temples` → … |
| `state` | string | Checkout / legacy FSM (optional) |
| `last_activity_at` | number | TTL for cart/checkout |

**Example:**

```json
{
  "preferred_lang": "hi",
  "preferred_lang_set": true,
  "active_submenu_id": "menu_gangasagar",
  "submenu_stack": ["home", "menu_melas"]
}
```

---

## 5. “Training” the chatbot (data ops, not fine-tuning)

This stack uses **RAG + profile intents + LLM synthesis**, not custom model training.

| Step | Action | Collection |
|------|--------|------------|
| 1 | Register tenant, bind WABA | `tenants` |
| 2 | Publish menu + intent stubs | `tenant_profile_versions` |
| 3 | Upload PDFs per place | `admin_files` → `knowledge_base` |
| 4 | Rebuild embeddings / FAISS | `cached_embeddings` |
| 5 | Add FAQ rows for hard facts | `tenant_faq` |
| 6 | Enrich intents from KB (optional) | `tenant_profile_versions` via script |
| 7 | Run WhatsApp evals | `chat_history` → eval cases |
| 8 | Fix gaps | New KB/FAQ rows, not prompt-only |

**Scripts (spiritual):**

- `scripts/register_spiritual_tenant.py`
- `scripts/publish_spiritual_menu.py`
- `scripts/enrich_spiritual_intents_from_kb.py`
- `scripts/bootstrap_mongodb.py`

---

## 6. Indexes and invariants (checklist)

| Invariant | Enforcement |
|-----------|-------------|
| One conversation row per `(tenant_id, wa_id)` | Unique PK on `user_states` |
| Current profile version | `tenant_profile_versions.is_current` + `tenant_id` |
| KB scoped per tenant | `knowledge_base.tenant_id` + `idx_kb_tenant` |
| FAQ dedup | `tenant_faq.content_hash` + `uq_tenant_faq_content_hash` |
| Chat filterable by tenant | Index `chat_history` on `(tenant_id, wa_id, created_at)` |

After schema changes, run bootstrap/preflight:

```powershell
python scripts/bootstrap_mongodb.py
python scripts/mongodb_preflight.py
```

---

## 7. Optional future: `pilgrimage_entities` catalog

Not required today: place keys live in code (`_SPIRITUAL_PLACE_QUERY`) and menu defaults (`shared/tenancy/defaults.py`). If you want **admin-managed** places without redeploying code, add a collection:

```json
{
  "tenant_id": "spiritual",
  "place_key": "cd_gangotri",
  "display_name": "Gangotri Temple",
  "menu_submenu_id": "menu_cd_gangotri",
  "search_aliases": ["gangotri", "bhagirathi"],
  "kb_sources": ["gangotri_char_dham.pdf"],
  "enabled": true
}
```

Retrieval would join `place_key` from `active_submenu_id` → catalog → filtered KB search. **Only add this when marketing needs to add temples without code changes.**

---

## 8. Admin menu APIs (main + submenu)

Stored shape matches WhatsApp runtime:

| Field | Meaning |
|-------|---------|
| `menu.buttons[]` | Home / **main** list |
| `menu.submenus{id: buttons[]}` | Nested lists |
| `opens_submenu` on a button | Tap opens that submenu id |

**List / page-data** (`POST /api/admin/tenants/menu/list`, admin `page-data` for `menu` / `profile-menu`) returns the **live published** menu only (`source: "live"`):

- `menu.buttons`, `menu.submenus` (same payload as WhatsApp)
- `menu.hierarchy` — nested tree (`level`: `main` \| `submenu`, `children`, `parent_id`)
- `main_count`, `submenu_count`
- `has_draft` — true if an unpublished draft exists (not shown in `menu`)
- `live_menu` — same object as `menu` (compat for older clients)

**WhatsApp phone preview** (`POST /api/admin/tenants/menu/whatsapp-preview`, same session auth as list) also uses **live only**:

- `screens[]` — one entry per home + each submenu id
- each screen has `messages` / `whatsapp` in live interactive shape (`kind`: `list` \| `buttons`, sections/rows or reply buttons)
- `navigation` / row `opens_screen` — tap path for the frontend mock
- Smart Switch + 10-row batches match the bot send path

**Add / update / delete** accept:

| Body field | Meaning |
|------------|---------|
| `parent_submenu` | Omit / `main` = home list; else e.g. `menu_melas` to edit that nested list |
| `opens_submenu` | Make this row open a nested list (creates empty submenu slot if needed) |

**Auto-bifurcation** copies vertical default submenu trees for any parent with `opens_submenu`, and can promote dataset category groups into main + submenus.

---

## 9. Related docs

- `docs/MONGODB_FRESH_START.md` — bootstrap and migration status  
- `backend/db/mongo_schema.json` — full collection definitions  
- `shared/tenancy/schemas.py` — `TenantProfile` Pydantic model  
- `backend/services/menu_api_hierarchy.py` — hierarchy helpers