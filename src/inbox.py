"""Load curated Flutter leads dropped into inbox/*.json for jobhunt-pipeline."""
import json
import os
import re

VALID_URL_RE = re.compile(r"^https?://[^\s]+$", re.I)


def _normalize_workplace(val):
    s = str(val or "").strip().lower()
    if "remote" in s:
        return "remote"
    if "hybrid" in s:
        return "hybrid"
    if "onsite" in s or "on-site" in s or "in-person" in s:
        return "onsite"
    return ""


def _pick_url(item):
    for key_name in ("url", "apply", "source"):
        candidate = str(item.get(key_name) or "").strip()
        if VALID_URL_RE.match(candidate):
            return candidate
    return ""


def _extract_entries(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for container_key in ("leads", "jobs", "items"):
            val = payload.get(container_key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                return list(val.values())
        if payload.get("role") or payload.get("title"):
            return [payload]
    return []


def _item_to_raw(item, source_file):
    if not isinstance(item, dict):
        return None
    track = str(item.get("track") or "").strip().lower()
    if track and track != "flutter":
        return None

    company = str(item.get("company") or item.get("organization") or "").strip()
    role = str(item.get("role") or item.get("title") or "").strip()
    url = _pick_url(item)
    if not company or not role or not url:
        return None

    jd_parts = []
    seen_parts = set()
    for field in ("jd", "experience", "requirements", "evidence", "notes"):
        text = str(item.get(field) or "").strip()
        if text and text not in seen_parts:
            seen_parts.add(text)
            jd_parts.append(text)
    jd = "\n\n".join(jd_parts)

    posted = str(item.get("posted") or item.get("seen") or item.get("checked") or "").strip()[:10]
    workplace = _normalize_workplace(item.get("workplace") or item.get("mode"))
    ats = str(item.get("ats") or "Inbox").strip() or "Inbox"
    return {
        "company": company,
        "role": role,
        "url": url,
        "location": str(item.get("location") or "").strip(),
        "workplace": workplace,
        "jd": jd,
        "posted": posted,
        "ats": ats,
        "inbox_file": source_file,
    }


def fetch_inbox(inbox_dir, log):
    """Read inbox/flutter_leads.json and any inbox/*.json drop-ins into normalized raw jobs."""
    if not inbox_dir or not os.path.isdir(inbox_dir):
        return []
    files = sorted(f for f in os.listdir(inbox_dir) if f.endswith(".json") and not f.startswith("."))
    if not files:
        return []

    out = []
    for name in files:
        path = os.path.join(inbox_dir, name)
        try:
            with open(path, encoding="utf-8") as fh:
                payload = json.load(fh)
        except Exception as exc:
            log.append(f"inbox/{name}: error {type(exc).__name__}: {str(exc)[:100]}")
            continue

        entries = _extract_entries(payload)
        kept = 0
        for item in entries:
            raw = _item_to_raw(item, name)
            if raw is not None:
                out.append(raw)
                kept += 1
        log.append(f"inbox/{name}: {kept}/{len(entries)} Flutter leads")
    return out
