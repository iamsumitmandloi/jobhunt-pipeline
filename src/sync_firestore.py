"""Sync jobhunt-pipeline directly with Flutter Job Hunt Firestore (sumit-job-hunt).

Subcommands:
  --export-seen PATH   Export {id,url,company,role} from Firestore users/{uid}/jobs to a temp file
                       (keeps private tracker history outside the public git repository).
  --push               Push unseen candidates from data/new_jobs.json into users/{uid}/jobs,
                       auto-skipping C-fit / sub-floor roles and optionally enriching A/B matches
                       via the Gemini Interactions API (`google-genai`).

Gracefully no-ops (exit 0) if FIREBASE_SERVICE_ACCOUNT / GOOGLE_APPLICATION_CREDENTIALS
and FIRESTORE_EMULATOR_HOST are all unset.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))
from normalize import canon_url, key  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ALLOWED_KEYS = {
    "added", "appliedOn", "applyType", "company", "exp", "fit", "gaps",
    "goodToHave", "interviewQs", "jd", "jdKeywords", "location", "match",
    "mustHave", "notes", "posted", "role", "roleType", "salary",
    "skipReason", "source", "status", "updated", "url", "workplace",
}
VALID_STATUSES = {
    "shortlisted", "approved", "applied", "screen",
    "interview", "offer", "rejected", "skipped",
}
VALID_FITS = {"A", "B", "C", "D", ""}
VALID_ROLE_TYPES = {
    "flutter", "mobile", "android", "ios",
    "fullstack", "qa", "react-native", "other", "",
}

ENRICH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fit": {"type": "string", "enum": ["A", "B", "C"]},
        "salary": {"type": "string"},
        "match": {"type": "string"},
        "gaps": {"type": "string"},
        "interviewQs": {"type": "array", "items": {"type": "string"}},
        "skip": {"type": "boolean"},
        "skipReason": {"type": "string"},
    },
    "required": ["fit", "salary", "match", "gaps", "interviewQs", "skip", "skipReason"],
    "additionalProperties": False,
}


def ist_today() -> str:
    return dt.datetime.now(IST).strftime("%Y-%m-%d")


def _clean_str_list(val: Any, limit: int) -> list[str]:
    if not isinstance(val, list):
        return []
    out: list[str] = []
    for item in val:
        s = str(item or "").strip()
        if s:
            out.append(s[:300])
        if len(out) >= limit:
            break
    return out


def sanitize_job_doc(raw: dict[str, Any], target_status: str, today: str | None = None) -> dict[str, Any]:
    """Produce a Firestore job document strictly conforming to sumit-job-hunt rules."""
    day_str = (today or ist_today())[:40]
    role = str(raw.get("role") or "").strip()[:300]
    company = str(raw.get("company") or "").strip()[:200]
    if not role or not company:
        raise ValueError("Job must have non-empty role and company")

    url = str(raw.get("url") or "").strip()[:2000]
    if not (url.startswith("https://") or url.startswith("http://")):
        url = ""

    fit = str(raw.get("fit") or "").strip().upper()
    if fit not in VALID_FITS:
        fit = ""

    rt = str(raw.get("roleType") or "").strip().lower()
    if rt not in VALID_ROLE_TYPES:
        rt = "other"

    status = target_status if target_status in VALID_STATUSES else "shortlisted"
    doc: dict[str, Any] = {
        "added": str(raw.get("added") or day_str)[:40],
        "company": company,
        "role": role,
        "url": url,
        "location": str(raw.get("location") or "")[:2000],
        "workplace": str(raw.get("workplace") or "")[:100],
        "roleType": rt,
        "fit": fit,
        "exp": str(raw.get("exp") or "")[:2000],
        "source": str(raw.get("source") or "Auto: Pipeline")[:2000],
        "applyType": str(raw.get("applyType") or "")[:2000],
        "jd": str(raw.get("jd") or "")[:24000],
        "mustHave": _clean_str_list(raw.get("mustHave"), 100),
        "goodToHave": _clean_str_list(raw.get("goodToHave"), 100),
        "notes": str(raw.get("notes") or "")[:5000],
        "status": status,
        "updated": day_str,
    }
    if raw.get("match"):
        doc["match"] = str(raw["match"]).strip()[:2000]
    if raw.get("salary"):
        doc["salary"] = str(raw["salary"]).strip()[:2000]
    if raw.get("gaps"):
        doc["gaps"] = str(raw["gaps"]).strip()[:2000]
    iqs = _clean_str_list(raw.get("interviewQs"), 50)
    if iqs:
        doc["interviewQs"] = iqs
    if status == "skipped":
        reason = str(raw.get("skipReason") or "").strip()
        if not reason:
            reason = "C fit — auto-skipped by morning pipeline" if fit == "C" else "Skipped by morning pipeline"
        doc["skipReason"] = reason[:2000]

    # Assert allowlist invariant locally before hitting Firestore
    return {k: v for k, v in doc.items() if k in ALLOWED_KEYS}


def build_candidate_summary(resume_doc: dict[str, Any] | None, extra_notes: str = "") -> str:
    parts: list[str] = []
    if resume_doc:
        if resume_doc.get("headline"):
            parts.append(f"Headline: {resume_doc['headline']}")
        skills = resume_doc.get("skills")
        if isinstance(skills, list) and skills:
            parts.append("Resume skills: " + ", ".join(str(s) for s in skills[:60]))
        text = str(resume_doc.get("text") or "").strip()
        if text:
            parts.append("Resume summary:\n" + text[:3000])
    if extra_notes.strip():
        parts.append("Preferences & filtering constraints:\n" + extra_notes.strip()[:1500])
    if not parts:
        parts.append("Senior mobile / Flutter engineer targeting strong mid-senior product roles (skip internships, junior/0-2 yr roles, QA-only, or low pay).")
    return "\n\n".join(parts)


def enrich_with_gemini(
    job: dict[str, Any],
    candidate_summary: str,
    api_key: str,
    model: str = "gemini-helium",
    client: Any = None,
) -> dict[str, Any] | None:
    """Ask Gemini Interactions API for structured fit evaluation & interview Qs."""
    try:
        if client is None:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)

        prompt = (
            "Evaluate this mobile engineering job posting honestly against the candidate profile below.\n"
            "Rules:\n"
            "- fit='A' only for strong Flutter/mobile match at mid/senior level matching experience and fintech/product strengths.\n"
            "- fit='B' for solid partial match worth applying to.\n"
            "- fit='C' for weak/junior/underpaid/off-stack mismatch.\n"
            "- Set skip=true if the JD explicitly lists compensation under any stated floor, is intern/fresher/junior-only, QA/non-dev, or pure React Native/backend with no real Flutter/native mobile match.\n"
            "- Keep match/gaps concrete (1 sentence each) grounded strictly in the JD, and provide 3 targeted technical interview questions.\n\n"
            f"Candidate profile:\n{candidate_summary}\n\n"
            f"Job title: {job.get('role','')}\n"
            f"Company: {job.get('company','')}\n"
            f"Location: {job.get('location','')} ({job.get('workplace','')})\n"
            f"Experience parsed: {job.get('exp','')}\n"
            f"JD:\n{str(job.get('jd') or '')[:10000]}"
        )
        interaction = client.interactions.create(
            model=model,
            input=prompt,
            store=False,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": ENRICH_SCHEMA,
            },
        )
        text = getattr(interaction, "output_text", None)
        if not text:
            return None
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:  # pragma: no cover - defensive runtime fallback
        print(f"Warning: Gemini enrichment failed for {job.get('company')} ({exc})", file=sys.stderr)
        return None


def apply_enrichment(raw: dict[str, Any], enriched: dict[str, Any] | None, c_action: str = "skip") -> tuple[dict[str, Any], str]:
    merged = dict(raw)
    if enriched:
        if enriched.get("fit") in ("A", "B", "C"):
            merged["fit"] = enriched["fit"]
        if enriched.get("salary"):
            merged["salary"] = str(enriched["salary"]).strip()
        if enriched.get("match"):
            merged["match"] = str(enriched["match"]).strip()
        if enriched.get("gaps"):
            merged["gaps"] = str(enriched["gaps"]).strip()
        if isinstance(enriched.get("interviewQs"), list):
            merged["interviewQs"] = [str(q).strip() for q in enriched["interviewQs"] if str(q).strip()][:5]
        if enriched.get("skip"):
            merged["skipReason"] = str(enriched.get("skipReason") or "Filtered out by Gemini review").strip()
            return merged, "skipped"

    fit = str(merged.get("fit") or "").upper()
    if fit == "C":
        if c_action == "ignore":
            return merged, "ignore"
        if c_action == "skip":
            merged.setdefault("skipReason", "C fit — auto-skipped by morning pipeline")
            return merged, "skipped"
    return merged, "shortlisted"


def dedupe_candidates(
    raw_jobs: dict[str, dict[str, Any]],
    existing_jobs: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    seen_ids = {str(j.get("id") or "") for j in existing_jobs if j.get("id")}
    seen_urls = {canon_url(j.get("url")) for j in existing_jobs if j.get("url")}
    seen_keys = {key(j.get("company"), j.get("role")) for j in existing_jobs if j.get("company") and j.get("role")}
    out: list[tuple[str, dict[str, Any]]] = []
    for jid, raw in raw_jobs.items():
        if not isinstance(raw, dict):
            continue
        role = str(raw.get("role") or "").strip()
        company = str(raw.get("company") or "").strip()
        if not role or not company:
            continue
        cu = canon_url(raw.get("url"))
        ck = key(company, role)
        if jid in seen_ids or (cu and cu in seen_urls) or ck in seen_keys:
            continue
        seen_ids.add(jid)
        if cu:
            seen_urls.add(cu)
        seen_keys.add(ck)
        out.append((jid, raw))
    return out


def init_firestore_client():
    project_id = os.environ.get("FIREBASE_PROJECT_ID", "sumit-job-hunt").strip() or "sumit-job-hunt"
    sa_raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    gac_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()

    if not sa_raw and not (gac_path and os.path.exists(gac_path)):
        if os.environ.get("FIRESTORE_EMULATOR_HOST"):
            from google.auth.credentials import AnonymousCredentials  # type: ignore
            from google.cloud import firestore as gc_firestore  # type: ignore

            return gc_firestore.Client(project=project_id, credentials=AnonymousCredentials())
        return None

    import firebase_admin  # type: ignore
    from firebase_admin import credentials, firestore  # type: ignore

    if not firebase_admin._apps:
        cred = credentials.Certificate(json.loads(sa_raw) if sa_raw else gac_path)
        firebase_admin.initialize_app(cred, {"projectId": project_id})
    return firestore.client()


def resolve_uid(fs_client: Any) -> str:
    uid = os.environ.get("FIREBASE_UID", "").strip()
    if uid:
        return uid
    email = os.environ.get("FIREBASE_USER_EMAIL", "").strip()
    if email:
        from firebase_admin import auth  # type: ignore

        return auth.get_user_by_email(email).uid
    raise RuntimeError("Set FIREBASE_UID or FIREBASE_USER_EMAIL when syncing to Firestore")


def fetch_existing_jobs(fs_client: Any, uid: str) -> list[dict[str, Any]]:
    col = fs_client.collection("users").document(uid).collection("jobs")
    rows: list[dict[str, Any]] = []
    for snap in col.stream():
        d = snap.to_dict() or {}
        rows.append({
            "id": snap.id,
            "url": d.get("url") or "",
            "company": d.get("company") or "",
            "role": d.get("role") or "",
        })
    return rows


def commit_batches(fs_client: Any, ops: list[tuple[Any, dict[str, Any]]], chunk_size: int = 350) -> int:
    written = 0
    for i in range(0, len(ops), chunk_size):
        batch = fs_client.batch()
        chunk = ops[i : i + chunk_size]
        for ref, payload in chunk:
            batch.set(ref, payload)
        batch.commit()
        written += len(chunk)
    return written


def has_firestore_auth() -> bool:
    return bool(
        os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
        or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        or os.environ.get("FIRESTORE_EMULATOR_HOST", "").strip()
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sync jobhunt-pipeline with sumit-job-hunt Firestore")
    ap.add_argument("--export-seen", metavar="PATH", help="Write seen jobs JSON array for run.py --tracker")
    ap.add_argument("--push", action="store_true", help="Push new_jobs.json into Firestore users/{uid}/jobs")
    ap.add_argument("--input", default="data/new_jobs.json", help="Path to new_jobs.json")
    ap.add_argument("--c-action", choices=["skip", "ignore", "shortlist"], default="skip", help="How to handle C-fit jobs")
    ap.add_argument("--drop-skipped", action="store_true", help="Do not write skipped jobs (e.g. Gemini-rejected or C-fit) to Firestore")
    ap.add_argument("--jobs-only", action="store_true", help="Push job + JD only (skip Gemini enrichment and clear mustHave/goodToHave/interviewQs/match/gaps)")
    ap.add_argument("--max-enrich", type=int, default=25, help="Max non-C new jobs per run to enrich with Gemini")
    ap.add_argument("--dry-run", action="store_true", help="Preview counts without writing to Firestore")
    args = ap.parse_args(argv)

    if not args.export_seen and not args.push:
        ap.error("Specify --export-seen PATH and/or --push")

    if not has_firestore_auth():
        print("Firestore auth not configured; skipping sync.")
        return 0

    fs_client = init_firestore_client()
    if fs_client is None:
        print("Firestore client not initialized; skipping sync.")
        return 0

    uid = resolve_uid(fs_client)
    existing = fetch_existing_jobs(fs_client, uid)

    if args.export_seen:
        out_path = Path(args.export_seen)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(existing))
        print(f"Exported {len(existing)} existing job signatures to {out_path}")

    if args.push:
        in_path = Path(args.input)
        if not in_path.exists():
            print(f"No pipeline output at {in_path}; nothing to push.")
            return 0
        payload = json.loads(in_path.read_text())
        raw_jobs = payload.get("jobs") or {}
        candidates = dedupe_candidates(raw_jobs, existing)
        print(f"Pipeline candidates: {len(raw_jobs)} total, {len(candidates)} unseen in Firestore")
        if not candidates:
            return 0

        gemini_key = "" if args.jobs_only else os.environ.get("GEMINI_API_KEY", "").strip()
        gemini_model = os.environ.get("GEMINI_MODEL", "gemini-helium").strip() or "gemini-helium"
        candidate_summary = ""
        if gemini_key:
            resume_snap = fs_client.collection("users").document(uid).collection("profile").document("resume").get()
            resume_doc = resume_snap.to_dict() if resume_snap.exists else None
            candidate_summary = build_candidate_summary(resume_doc, os.environ.get("CANDIDATE_NOTES", ""))

        jobs_col = fs_client.collection("users").document(uid).collection("jobs")
        ops: list[tuple[Any, dict[str, Any]]] = []
        enriched_count = 0
        shortlisted_count = 0
        skipped_count = 0
        dropped_count = 0

        for jid, raw in candidates:
            enriched = None
            fit_hint = str(raw.get("fit") or "").upper()
            if gemini_key and fit_hint != "C" and enriched_count < args.max_enrich:
                enriched = enrich_with_gemini(raw, candidate_summary, gemini_key, model=gemini_model)
                if enriched is not None:
                    enriched_count += 1

            merged, action = apply_enrichment(raw, enriched, c_action=args.c_action)
            if action == "ignore" or (args.drop_skipped and action == "skipped"):
                dropped_count += 1
                continue
            if args.jobs_only:
                merged = {
                    **merged,
                    "mustHave": [],
                    "goodToHave": [],
                    "interviewQs": [],
                    "match": "",
                    "gaps": "",
                }

            doc_data = sanitize_job_doc(merged, action)
            ops.append((jobs_col.document(jid), doc_data))
            if action == "skipped":
                skipped_count += 1
            else:
                shortlisted_count += 1

        print(
            f"Prepared Firestore writes: {shortlisted_count} shortlisted, {skipped_count} skipped, "
            f"{dropped_count} dropped ({enriched_count} Gemini-enriched)"
        )
        if not args.dry_run and ops:
            written = commit_batches(fs_client, ops)
            print(f"Committed {written} new jobs to Firestore users/{uid}/jobs")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
