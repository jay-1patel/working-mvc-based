"""Shared Super Admin page registry for unified dropdown + page-data APIs.

Canonical names are taken from existing privilege keys and frontend route
view ids (see ``backend/db/privileges.py`` and recovered
``frontend/src/lib/menu-privileges.ts`` / ``App.tsx`` / ``app-shell.tsx``).

Canonical pages:
  customer, chats, website_crawler, menu, profile-menu, setup_chatbot,
  audit-history, errors, privileges
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet


@dataclass(frozen=True)
class SuperAdminPage:
    """One Super Admin console page."""

    name: str
    kind: str  # "tenants" | "admins"
    description: str
    aliases: FrozenSet[str] = frozenset()


# Single source of truth — exact strings already used in the product.
SUPER_ADMIN_PAGES: dict[str, SuperAdminPage] = {
    # Privilege key ``customer``; nav id ``customers``.
    "customer": SuperAdminPage(
        name="customer",
        kind="tenants",
        description="Customer records for the selected company admin's tenant",
        aliases=frozenset({"customers"}),
    ),
    # Privilege key ``chats``; nav id ``inbox`` (label: Chats).
    "chats": SuperAdminPage(
        name="chats",
        kind="tenants",
        description="Inbox / chat queue for the selected tenant",
        aliases=frozenset({"inbox", "chat"}),
    ),
    # Privilege key ``website_crawler``; nav id ``website-crawler``.
    "website_crawler": SuperAdminPage(
        name="website_crawler",
        kind="tenants",
        description="Crawl runs, staged data, and schedule",
        aliases=frozenset({
            "website-crawler",
            "crawler",
            "crawl",
            "website-knowledge",
            "uploads",
        }),
    ),
    # Privilege key / nav id ``menu`` (WhatsApp menu).
    "menu": SuperAdminPage(
        name="menu",
        kind="tenants",
        description="WhatsApp menu data for the selected tenant",
        aliases=frozenset({"whatsapp"}),
    ),
    # Nav id ``profile-menu`` (WhatsApp → Profile menu; gated by setup_chatbot).
    "profile-menu": SuperAdminPage(
        name="profile-menu",
        kind="tenants",
        description="Profile menu / menu-setup configuration for the selected tenant",
        aliases=frozenset({"profile_menu", "menu-edit", "menu_edit"}),
    ),
    # Privilege key ``setup_chatbot`` (Set up chatbot / onboarding setup).
    "setup_chatbot": SuperAdminPage(
        name="setup_chatbot",
        kind="tenants",
        description="Tenant profile / onboarding setup data",
        aliases=frozenset({"setup-chatbot", "settings"}),
    ),
    # Frontend route view ``audit-history`` (Activity log).
    "audit-history": SuperAdminPage(
        name="audit-history",
        kind="tenants",
        description="Audit history filtered to the selected tenant",
        aliases=frozenset({"audit"}),
    ),
    # Frontend route view ``errors`` (Errors & health).
    "errors": SuperAdminPage(
        name="errors",
        kind="tenants",
        description="API / application errors for the selected tenant",
        aliases=frozenset({"error"}),
    ),
    # Frontend route view ``privileges``.
    "privileges": SuperAdminPage(
        name="privileges",
        kind="admins",
        description="Menu privileges for the selected company admin",
        aliases=frozenset({"auth", "team", "users", "people", "admins"}),
    ),
}

CANONICAL_PAGE_NAMES: FrozenSet[str] = frozenset(SUPER_ADMIN_PAGES.keys())

# Build alias map without destroying underscore privilege keys.
# Lookup tries: raw lowercased, hyphenated form, underscored form.
_ALIAS_TO_CANONICAL: dict[str, str] = {}
for _canonical, _meta in SUPER_ADMIN_PAGES.items():
    _ALIAS_TO_CANONICAL[_canonical] = _canonical
    _ALIAS_TO_CANONICAL[_canonical.replace("_", "-")] = _canonical
    _ALIAS_TO_CANONICAL[_canonical.replace("-", "_")] = _canonical
    for _alias in _meta.aliases:
        _ALIAS_TO_CANONICAL[_alias] = _canonical
        _ALIAS_TO_CANONICAL[_alias.replace("_", "-")] = _canonical
        _ALIAS_TO_CANONICAL[_alias.replace("-", "_")] = _canonical


def normalize_page_key(page: str | None) -> str:
    """Lowercase trim only — preserve underscore vs hyphen for lookup variants."""
    return str(page or "").strip().lower()


def resolve_canonical_page(page: str | None) -> str | None:
    """Return canonical page name, or None if unsupported / missing."""
    key = normalize_page_key(page)
    if not key:
        return None
    if key in _ALIAS_TO_CANONICAL:
        return _ALIAS_TO_CANONICAL[key]
    hyphen = key.replace("_", "-")
    if hyphen in _ALIAS_TO_CANONICAL:
        return _ALIAS_TO_CANONICAL[hyphen]
    underscored = key.replace("-", "_")
    if underscored in _ALIAS_TO_CANONICAL:
        return _ALIAS_TO_CANONICAL[underscored]
    return None


def page_kind(canonical: str) -> str:
    return SUPER_ADMIN_PAGES[canonical].kind


UNIFIED_ADMIN_API_PATHS: FrozenSet[str] = frozenset({
    "/api/admin/dropdown",
    "/api/admin/page-data",
})
