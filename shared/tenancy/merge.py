"""Deep merge for tenant profile layers.

Rules, in order of importance:
  * dicts merge key-by-key
  * ``keyed`` lists of named objects merge BY NAME, not by position — a tenant
    that ships one flow replaces that flow and keeps every other default flow
    (flows, intents, menu buttons)
  * other lists REPLACE, never append
  * scalars and ``None`` on the right-hand side never clobber the left

The left layer is always lower precedence (vertical defaults), the right layer
is higher (file, then DB).

Why keyed merging for named objects: "lists replace" is right for a list of
phrases but wrong for a list of definitions. If a tenant publishes a single
changed flow, wholesale replacement would silently delete the other five
default flows. Names give us per-item overrides plus a ``__remove__`` escape
hatch for genuinely deleting a default:

    {"flows": [{"name": "get_quote", "success_message": "New text"}]}
    {"intents": [{"name": "place_order", "__remove__": true}]}
    {"menu": {"buttons": [{"id": "menu_view_cart", "__remove__": true}]}}

Publish-time menu merge keeps a button the higher layer simply omits, appends
a new id, and deletes a button only for an explicit ``__remove__`` tombstone.
``merge_menu_buttons_additive`` is the auto-bifurcate re-upload rule: copy
every saved row unchanged and append options that are not already there,
instead of writing tombstones for the ones the new PDF left out.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping

# path (tuple of keys) -> the field that names each item
KEYED_PATHS: Dict[tuple, str] = {
    ("flows",): "name",
    ("intents",): "name",
    ("menu", "buttons"): "id",
}

REMOVE_KEY = "__remove__"

# WhatsApp list menus show at most 10 rows. menu/add rejects an 11th enabled
# option; re-upload saves the overflow as disabled instead of dropping it.
WHATSAPP_MENU_ENABLED_LIMIT = 10


def deep_merge(base: Any, override: Any, path: tuple = ()) -> Any:
    """Merge ``override`` onto ``base``. Returns a new structure."""
    if isinstance(base, Mapping) and isinstance(override, Mapping):
        out: Dict[str, Any] = dict(base)
        for key, val in override.items():
            child_path = path + (key,)
            if key in out:
                out[key] = deep_merge(out[key], val, child_path)
            else:
                out[key] = _copy(val, child_path, draft=False)
        return out
    if isinstance(base, list) and isinstance(override, list):
        key_field = KEYED_PATHS.get(path)
        if key_field and _is_named(base, key_field, path) and _is_named(override, key_field, path):
            return _merge_named(base, override, key_field, path)
        # Lists replace wholesale.
        return _copy(override, path, draft=False)
    if override is None:
        return _copy(base, path)
    return _copy(override, path, draft=False)


def _is_named(items: List[Any], key_field: str, path: tuple = ()) -> bool:
    if not items:
        return True
    # Menu buttons may arrive without an id (older LLM bifurcator writes). They
    # still carry a title, so treat them as keyed — _canonicalize_keyed_item
    # synthesizes the id — instead of letting the list replace defaults
    # wholesale (which both duplicated and then invalidated the whole profile).
    menu_titles = path == ("menu", "buttons")
    for i in items:
        if not isinstance(i, Mapping):
            return False
        if key_field in i:
            continue
        if menu_titles and str(i.get("title") or "").strip():
            continue
        return False
    return True


def _normalize_keyed_name(name: str, path: tuple, key_field: str) -> str:
    """Match keyed-list names. Menu button ids equate hyphen and underscore.

    PDF/kit slugify historically emitted ``menu-products`` while vertical
    defaults use ``menu_products``. Without normalizing, both survive merge
    and the menu editor / WhatsApp list show Cards, Loans, etc. twice.
    """
    raw = str(name or "").strip()
    if path == ("menu", "buttons") and key_field == "id":
        return re.sub(r"[-_\s]+", "_", raw.casefold()).strip("_")
    return raw


def _canonicalize_keyed_item(item: Mapping, path: tuple, key_field: str) -> Dict[str, Any]:
    """Rewrite menu button ids to underscore form so hyphen clones cannot stick.

    A button with no id at all gets one synthesized from its title, so it can
    still merge/dedupe by key instead of breaking the keyed merge entirely.
    """
    out = dict(item)
    if path == ("menu", "buttons") and key_field == "id":
        raw = str(out.get("id") or "").strip()
        if not raw:
            raw = str(out.get("title") or "").strip()
        canon = re.sub(r"[-_\s]+", "_", raw.lower()).strip("_")
        if not canon:
            canon = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
        if canon:
            out["id"] = canon
    return out


def _menu_title_key(item: Mapping) -> str:
    """Normalized menu title used to collapse PDF clones of vertical defaults."""
    return re.sub(
        r"[-_\s]+",
        "_",
        str(item.get("title") or "").strip().casefold(),
    ).strip("_")


def _menu_ids_are_clones(existing_id: str, incoming_id: str, title_key: str) -> bool:
    """True when incoming is a kit/PDF slug of the same default row.

    Collapses ``menu_properties`` ↔ ``explore_properties`` and
    ``menu_services`` ↔ ``our_services``, but keeps two intentional PDF rows
    that only share a display title (e.g. two "Talk to Sales" with ids
    ``menu_human`` and ``talk_to_sales``).
    """
    ex = _normalize_keyed_name(existing_id, ("menu", "buttons"), "id")
    ch = _normalize_keyed_name(incoming_id, ("menu", "buttons"), "id")
    if not ex or not ch:
        return False
    if ex == ch:
        return True
    title_key = _normalize_keyed_name(title_key, ("menu", "buttons"), "id")

    def _stem(mid: str) -> str:
        return mid[5:] if mid.startswith("menu_") else mid

    def _slug_matches_default(default_id: str, slug: str) -> bool:
        if not default_id.startswith("menu_"):
            return False
        stem = _stem(default_id)
        if not stem:
            return False
        # menu_properties ↔ properties / explore_properties
        # menu_services ↔ our_services (stem appears in slug)
        # menu_human ↔ talk_to_sales must NOT match ("human" not in slug)
        return stem == slug or stem in slug or (stem in title_key and slug == title_key and stem in slug)

    if ex.startswith("menu_") and not ch.startswith("menu_"):
        return _slug_matches_default(ex, ch)
    if ch.startswith("menu_") and not ex.startswith("menu_"):
        return _slug_matches_default(ch, ex)
    return False


def _merge_named(base: List[Any], override: List[Any], key_field: str, path: tuple) -> List[Any]:
    """Per-item override by name. Base order is preserved, new items appended."""
    merged: List[Any] = []
    index: Dict[str, int] = {}
    title_index: Dict[str, int] = {}
    match_titles = path == ("menu", "buttons") and key_field == "id"

    def _remember(name: str, title_key: str, pos: int) -> None:
        index[name] = pos
        if match_titles and title_key:
            title_index[title_key] = pos

    def _lookup(name: str, title_key: str, incoming_id: str = "") -> int | None:
        if name in index:
            return index[name]
        if match_titles and title_key and title_key in title_index:
            pos = title_index[title_key]
            existing = merged[pos] if pos < len(merged) and merged[pos] else None
            if existing is None:
                return pos
            ex_id = str(existing.get(key_field) or "")
            if incoming_id and not _menu_ids_are_clones(ex_id, incoming_id, title_key):
                return None
            return pos
        # Slug clone of a menu_* default even when the PDF title differs
        # (Explore Properties → menu_properties / Properties).
        if match_titles and incoming_id:
            for ex_name, pos in index.items():
                existing = merged[pos] if pos < len(merged) else None
                if not existing:
                    continue
                if _menu_ids_are_clones(ex_name, incoming_id, title_key):
                    return pos
        return None

    for item in base:
        if item.get(REMOVE_KEY):
            continue
        cleaned = _canonicalize_keyed_item(_strip_remove(item), path, key_field)
        name = _normalize_keyed_name(str(cleaned.get(key_field, "")), path, key_field)
        title_key = _menu_title_key(cleaned) if match_titles else ""
        if _lookup(name, title_key, name) is not None:
            # Same layer listed menu_products and menu-products / same title twice.
            continue
        _remember(name, title_key, len(merged))
        merged.append(cleaned)

    for item in override:
        title_key = _menu_title_key(item) if match_titles else ""
        if item.get(REMOVE_KEY):
            name = _normalize_keyed_name(str(item.get(key_field, "")), path, key_field)
            pos = _lookup(name, title_key, name)
            if pos is not None:
                merged[pos] = None  # tombstone
            continue
        cleaned = _canonicalize_keyed_item(_strip_remove(item), path, key_field)
        # Name from the canonicalized item: an id-less button gets its
        # synthesized id here, so two such buttons never collide on "".
        name = _normalize_keyed_name(str(cleaned.get(key_field, "")), path, key_field)
        title_key = _menu_title_key(cleaned) if match_titles else title_key
        pos = _lookup(name, title_key, name)
        if pos is not None:
            current = merged[pos]
            if current:
                combined = deep_merge(current, cleaned, path)
                # Keep the surviving slot's id (defaults win over PDF slug clones).
                combined[key_field] = current.get(key_field) or cleaned.get(key_field)
                merged[pos] = combined
                _remember(
                    _normalize_keyed_name(str(combined.get(key_field, "")), path, key_field),
                    _menu_title_key(combined) if match_titles else "",
                    pos,
                )
            else:
                merged[pos] = cleaned
                _remember(name, title_key, pos)
        else:
            _remember(name, title_key, len(merged))
            merged.append(cleaned)

    return [i for i in merged if i is not None]


def _strip_remove(item: Mapping) -> Dict[str, Any]:
    """Drop the __remove__ marker so it never reaches pydantic validation."""
    return {k: v for k, v in item.items() if k != REMOVE_KEY}


def merge_layers(*layers: Any) -> Dict[str, Any]:
    """Left-to-right merge of profile layers, lowest precedence first."""
    result: Dict[str, Any] = {}
    for layer in layers:
        if not layer:
            continue
        if not isinstance(layer, Mapping):
            raise TypeError(f"profile layer must be a mapping, got {type(layer).__name__}")
        result = deep_merge(result, layer, ())
    return result


def _menu_title_identity(title: Any) -> str:
    """Case-insensitive title with surrounding whitespace removed."""
    return str(title or "").strip().casefold()


def _menu_option_matches(existing: Mapping, incoming: Mapping) -> bool:
    """True when ``incoming`` repeats an option already on the menu.

    Same id, hyphen/underscore-normalized id, or the same title
    (case-insensitive, whitespace-trimmed). The saved row wins. Stem-only
    similarities (``menu_forex`` vs ``explore_forex``) are different options
    when the titles differ.
    """
    in_id = str(incoming.get("id") or "").strip()
    ex_id = str(existing.get("id") or "").strip()
    if in_id and ex_id and in_id == ex_id:
        return True
    in_norm = _normalize_keyed_name(in_id, ("menu", "buttons"), "id")
    ex_norm = _normalize_keyed_name(ex_id, ("menu", "buttons"), "id")
    if in_norm and ex_norm and in_norm == ex_norm:
        return True
    in_title = _menu_title_identity(incoming.get("title"))
    ex_title = _menu_title_identity(existing.get("title"))
    if in_title and ex_title and in_title == ex_title:
        return True
    return False


def _menu_row_enabled(button: Mapping) -> bool:
    """Enabled rows count toward the WhatsApp cap. Tombstones never do."""
    if button.get(REMOVE_KEY):
        return False
    return bool(button.get("enabled", True))


def _next_menu_sort(buttons: List[Any]) -> int:
    """Sort value that places a new row after every current ``sort_order``."""
    highest: int | None = None
    for button in buttons:
        if not isinstance(button, Mapping) or button.get("sort_order") is None:
            continue
        try:
            value = int(button["sort_order"])
        except (TypeError, ValueError):
            continue
        if highest is None or value > highest:
            highest = value
    return 0 if highest is None else highest + 1


def merge_menu_buttons_additive(
    existing: List[Any],
    incoming: List[Any],
    *,
    enabled_limit: int = WHATSAPP_MENU_ENABLED_LIMIT,
) -> tuple[List[Any], Dict[str, int]]:
    """Keep every existing menu row and append only new options.

    Existing rows are copied unchanged. That includes manual edits, disabled
    options, and deliberate ``__remove__`` tombstones — a deleted option stays
    deleted when a later PDF names it again. An incoming option that matches
    an existing row by id, normalized id, or case-insensitive trimmed title is
    skipped. The same check applies to options already accepted from this PDF,
    so two new rows cannot share a name. Existing wins: the PDF copy is not
    written over the saved row.

    The enabled cap counts saved rows that are enabled and not tombstoned.
    New rows that would push that count past ``enabled_limit`` are stored with
    ``enabled`` false. Already-disabled incoming rows do not consume a slot.

    Returns ``(buttons, stats)`` with ``menu_buttons_added``,
    ``menu_buttons_skipped_duplicate``, and ``menu_buttons_added_disabled``.
    ``menu_buttons_added_disabled`` is the subset of added rows that were
    turned off to stay within the cap.
    """
    kept: List[Any] = []
    for button in existing or []:
        kept.append(dict(button) if isinstance(button, Mapping) else button)

    match_pool: List[Mapping] = [button for button in kept if isinstance(button, Mapping)]
    enabled_count = sum(1 for button in match_pool if _menu_row_enabled(button))
    sort_at = _next_menu_sort(kept)

    added = 0
    skipped = 0
    added_disabled = 0
    for button in incoming or []:
        if not isinstance(button, Mapping):
            continue
        # A PDF must not delete an option. Only an admin tombstone does that,
        # and those already live in ``existing``.
        if button.get(REMOVE_KEY):
            skipped += 1
            continue
        if any(_menu_option_matches(known, button) for known in match_pool):
            skipped += 1
            continue
        created = dict(button)
        wants_enabled = bool(created.get("enabled", True))
        if wants_enabled and enabled_count >= enabled_limit:
            created["enabled"] = False
            added_disabled += 1
        elif wants_enabled:
            enabled_count += 1
        created["sort_order"] = sort_at
        sort_at += 1
        kept.append(created)
        match_pool.append(created)
        added += 1

    return kept, {
        "menu_buttons_added": added,
        "menu_buttons_skipped_duplicate": skipped,
        "menu_buttons_added_disabled": added_disabled,
    }


def merge_drafts(base: Any, override: Any, path: tuple = ()) -> Any:
    """Merge a new draft save over the pending draft, KEEPING ``__remove__`` markers.

    The draft is a partial layer: keyed lists (intents, flows, menu buttons)
    override lower layers by name, and a deletion is a tombstone that only the
    final live merge (``deep_merge`` in build_profile) may consume. Using
    ``deep_merge`` here would consume the tombstone the moment it is saved —
    the marker would never reach the published layer, and the deleted default
    would resurrect on publish. So this variant keeps markers in the result,
    drops the matching pending item, and lets a re-added id replace its marker.
    """
    if isinstance(base, Mapping) and isinstance(override, Mapping):
        out: Dict[str, Any] = dict(base)
        for key, val in override.items():
            child_path = path + (key,)
            if key in out:
                out[key] = merge_drafts(out[key], val, child_path)
            else:
                out[key] = _copy(val, child_path, draft=True)
        return out
    if isinstance(base, list) and isinstance(override, list):
        key_field = KEYED_PATHS.get(path)
        if key_field and _is_named(base, key_field) and _is_named(override, key_field):
            return _merge_named_drafts(base, override, key_field, path)
        # Unkeyed lists still replace wholesale.
        return _copy(override, path, draft=True)
    if override is None:
        return _copy(base)
    return _copy(override, path, draft=True)


def _merge_named_drafts(base: List[Any], override: List[Any], key_field: str, path: tuple) -> List[Any]:
    """Keyed merge for the draft layer, with tombstone preservation."""
    out: List[Any] = []
    index: Dict[str, int] = {}
    title_index: Dict[str, int] = {}
    match_titles = path == ("menu", "buttons") and key_field == "id"

    def _remember(name: str, title_key: str, pos: int) -> None:
        index[name] = pos
        if match_titles and title_key:
            title_index[title_key] = pos

    def _lookup(name: str, title_key: str, incoming_id: str = ""):
        if name in index:
            return index[name]
        if match_titles and title_key and title_key in title_index:
            pos = title_index[title_key]
            existing = out[pos] if pos < len(out) else None
            if existing is None:
                return pos
            ex_id = str(existing.get(key_field) or "")
            if incoming_id and not _menu_ids_are_clones(ex_id, incoming_id, title_key):
                return None
            return pos
        if match_titles and incoming_id:
            for ex_name, pos in index.items():
                existing = out[pos] if pos < len(out) else None
                if not existing:
                    continue
                if _menu_ids_are_clones(ex_name, incoming_id, title_key):
                    return pos
        return None

    for item in base:
        cleaned = _canonicalize_keyed_item(dict(item), path, key_field)
        name = _normalize_keyed_name(str(cleaned.get(key_field, "")), path, key_field)
        title_key = _menu_title_key(cleaned) if match_titles else ""
        if _lookup(name, title_key, name) is not None:
            continue
        _remember(name, title_key, len(out))
        out.append(cleaned)

    for item in override:
        cleaned = _canonicalize_keyed_item(dict(item), path, key_field)
        name = _normalize_keyed_name(str(cleaned.get(key_field, "")), path, key_field)
        title_key = _menu_title_key(cleaned) if match_titles else ""
        marker = bool(cleaned.get(REMOVE_KEY))
        pos = _lookup(name, title_key, name)
        if pos is not None:
            current = out[pos]
            # A marker replaces the pending item; re-adding a tombstoned id
            # replaces the marker. Neither case can deep-merge the two.
            if marker or current.get(REMOVE_KEY):
                out[pos] = cleaned
            else:
                combined = merge_drafts(current, cleaned, path)
                combined[key_field] = current.get(key_field) or cleaned.get(key_field)
                out[pos] = combined
            _remember(
                _normalize_keyed_name(str(out[pos].get(key_field, "")), path, key_field),
                _menu_title_key(out[pos]) if match_titles else "",
                pos,
            )
        else:
            # A tombstone for a name the draft never carried must persist too —
            # it is what deletes the *default* at publish time.
            _remember(name, title_key, len(out))
            out.append(cleaned)
    return out


def prune_nulls(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Drop ``None`` values so an override can't blank out a default by omission."""
    out: Dict[str, Any] = {}
    for key, val in payload.items():
        if val is None:
            continue
        if isinstance(val, Mapping):
            out[key] = prune_nulls(val)
        elif isinstance(val, list):
            out[key] = [prune_nulls(v) if isinstance(v, Mapping) else v for v in val]
        else:
            out[key] = val
    return out


def _copy(value: Any, path: tuple = (), *, draft: bool = False) -> Any:
    """Deep-copy a layer value.

    Keyed ``menu.buttons`` lists are canonicalized (hyphen → underscore) and
    de-duplicated even when the list is assigned fresh rather than merged onto
    an existing base — otherwise a PDF draft can ship both ``menu_cards`` and
    ``menu-cards`` and both survive into the editor.
    """
    if isinstance(value, Mapping):
        return {k: _copy(v, path + (k,), draft=draft) for k, v in value.items()}
    if isinstance(value, list):
        items = [_copy(v, path, draft=draft) for v in value]
        key_field = KEYED_PATHS.get(path)
        if key_field and _is_named(items, key_field, path):
            if draft:
                return _merge_named_drafts([], items, key_field, path)
            return _merge_named([], items, key_field, path)
        return items
    return value


def collect_strings(payload: Any) -> List[str]:
    """Every string leaf in a payload — used by the eval/forbidden-term linter."""
    out: List[str] = []
    if isinstance(payload, str):
        out.append(payload)
    elif isinstance(payload, Mapping):
        for v in payload.values():
            out.extend(collect_strings(v))
    elif isinstance(payload, list):
        for v in payload:
            out.extend(collect_strings(v))
    return out

