"""Talking to Mealie: list recipes, read one, write its nutrition, and tag what openPantry owns."""
import httpx
from fastapi import HTTPException

from . import settings

TAG = "openpantry"


def conn():
    url, tok = (settings.get("mealie_url") or "").rstrip("/"), settings.get("mealie_token")
    if not url or not tok:
        raise HTTPException(409, "Enter the Mealie address and token in Admin first.")
    return url, {"Authorization": f"Bearer {tok}"}


def _call(method, url, h, **kw):
    try:
        r = httpx.request(method, url, headers=h, timeout=30, **kw)
        r.raise_for_status()
        return r.json() if r.content else None
    except Exception as e:
        raise HTTPException(502, f"Mealie said no ({method} {url.split('/api/')[-1]}): {str(e)[:160]}")


def stamp(x):
    """When Mealie last changed a recipe. Empty if this Mealie version does not say."""
    return x.get("updatedAt") or x.get("dateUpdated") or ""


def list_all(url, h):
    out, page = [], 1
    while True:
        d = _call("GET", f"{url}/api/recipes", h, params={"page": page, "perPage": 100})
        out += d.get("items", [])
        if page >= int(d.get("total_pages") or 1) or not d.get("items"):
            return _only_mine(url, h, out)
        page += 1


def _only_mine(url, h, items):
    """Mealie lists every recipe in the household. Keep the ones created by the user the API token belongs to."""
    if settings.get("mealie_only_mine") == "0":
        return items
    try:
        me = _call("GET", f"{url}/api/users/self", h).get("id")
    except HTTPException:
        return items
    return [i for i in items if not me or not i.get("userId") or i.get("userId") == me]


def detail(url, h, slug):
    return _call("GET", f"{url}/api/recipes/{slug}", h)


def ensure_tag(url, h):
    for t in _call("GET", f"{url}/api/organizers/tags", h, params={"perPage": 1000}).get("items", []):
        if (t.get("name") or "").lower() == TAG:
            return t
    return _call("POST", f"{url}/api/organizers/tags", h, json={"name": TAG})


def push(url, h, slug, d, payload, tag):
    """Write the nutrition block, make sure it shows, and add the openpantry tag. Returns Mealie's updated recipe."""
    body = {"nutrition": payload}
    tags = list(d.get("tags") or [])
    if not any((t.get("name") or "").lower() == TAG for t in tags):
        tags.append(tag)
    body["tags"] = tags
    if isinstance(d.get("settings"), dict):
        body["settings"] = {**d["settings"], "showNutrition": True}
    return _call("PATCH", f"{url}/api/recipes/{slug}", h, json=body)


def media(url, h, mealie_id):
    """A recipe photo, streamed from Mealie on request and never stored here. None when Mealie has no photo."""
    try:
        r = httpx.request("GET", f"{url}/api/media/recipes/{mealie_id}/images/min-original.webp", headers=h, timeout=20)
    except Exception:
        return None
    if r.status_code != 200 or not r.content:
        return None
    return r.content, r.headers.get("content-type", "image/webp")
