"""Turn raw postings into Flutter Job Hunt tracker docs, filter to real fits, and dedupe."""
import re, hashlib, datetime as dt

def canon_url(u):
    u = (u or "").strip().split("#")[0]
    u = re.sub(r"\?.*$", "", u) if not re.search(r"(currentJobId|jk|jobId)=", u) else u
    return u.rstrip("/").lower().replace("http://", "https://").replace("/apply", "")

def key(company, role):
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    c = re.sub(r"\b(pvt|private|ltd|limited|inc|llc|technologies|technology|solutions|india)\b", "", norm(company)).strip()
    r = re.sub(r"\b(sr|senior|lead|ii|iii|2|3|l\d)\b", "", norm(role)).strip()
    return f"{c}|{r}"

def role_type(role, jd):
    t = (role or "").lower(); j = (jd or "").lower()
    if "flutter" in t or "dart" in t: return "flutter"
    if "android" in t and "ios" not in t: return "android"
    if re.search(r"\bios\b|swift", t) and "android" not in t: return "ios"
    if "flutter" in j[:3000]: return "flutter"
    return "mobile"

def years(jd):
    m = re.findall(r"(\d{1,2})\s*(?:\+|-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years|yrs)", (jd or "").lower())
    vals = [(int(a), int(b) if b else None) for a, b in m if 0 <= int(a) < 20 and (int(a) > 0 or b)]
    return vals[0] if vals else None

def split_sections(jd):
    low = (jd or "").lower()
    m = re.search(r"(nice to have|good to have|preferred|bonus|plus points|desirable)", low)
    return (jd[:m.start()], jd[m.start():]) if m else (jd, "")

def skills(cfg, jd):
    req, nice = split_sections(jd or "")
    has = lambda s, txt: re.search(r"(?<![a-z])" + re.escape(s.lower()).replace(r"\ ", r"[\s-]?") + r"(?![a-z])", txt.lower())
    must = [s for s in cfg["skills"] if has(s, req)]
    good = [s for s in cfg["skills"] if has(s, nice) and s not in must]
    return must[:12], good[:10]

def workplace(job):
    w = (job.get("workplace") or "").lower()
    if w: return "remote" if "remote" in w else "hybrid" if "hybrid" in w else "onsite"
    txt = (job.get("location", "") + " " + job.get("jd", "")[:1500]).lower()
    return "remote" if "remote" in txt else "hybrid" if "hybrid" in txt else "onsite"

def fit_grade(job, rt, yrs):
    score = 0
    score += 3 if rt == "flutter" else 2 if rt == "mobile" else 1
    t = job["role"].lower()
    if re.search(r"senior|sr\.?|lead|sde ?(2|ii|3|iii)|software engineer ii|staff", t): score += 1
    if yrs and 3 <= yrs[0] <= 7: score += 1
    if workplace(job) == "remote": score += 1
    if re.search(r"fintech|trading|bank|payments|broking|health", job.get("jd", "").lower()[:4000]): score += 1
    return "A" if score >= 6 else "B" if score >= 4 else "C"

def is_fit(cfg, job):
    t = job["role"].lower()
    if not re.search(cfg["title_must_match"], t, re.I): return False, "title"
    if re.search(cfg["title_exclude"], t + " "): return False, "title-excluded"
    kw = cfg.get("require_keyword")
    if kw and not re.search(kw, t + " " + (job.get("jd") or ""), re.I): return False, "no-keyword"
    loc = (job.get("location") or "").lower()
    if not cfg.get("allow_foreign") and loc.strip() and not re.search(cfg["location_ok"], loc):
        return False, "location"
    y = years(job.get("jd")) or years((job.get("url") or "").replace("-", " "))
    if y and (y[0] > cfg["max_years"] or (y[1] and y[1] < cfg["min_years"])): return False, f"years {y}"
    if re.search(r"react native", t) and "flutter" not in t: return False, "react-native-only"
    jd = (job.get("jd") or "")
    if re.search(r"\bfreshers?\b|0\s*(?:-|–|to)\s*[12]\s*(?:years|yrs)", jd.lower()[:3000]): return False, "junior-jd"
    pay = [int(float(x.replace(",", ""))) for x in re.findall(r"₹\s*([\d,]+(?:\.\d+)?)[^\n₹]{0,25}?(?:-\s*₹\s*[\d,\.]+\s*)?per month", jd)]
    if pay and max(pay) < cfg.get("max_monthly_pay_floor", 0): return False, "low-pay"
    min_lpa = cfg.get("min_lpa", 0)
    if min_lpa:
        lpa_caps = []
        for a, b in re.findall(r"(\d+(?:\.\d+)?)\s*(?:[-–to]+\s*(\d+(?:\.\d+)?))?\s*(?:lpa|lakhs?\s*(?:per\s*annum|p\.?a\.?))\b", jd, re.I):
            hi = float(b or a)
            if 1.0 <= hi <= 200.0:
                lpa_caps.append(hi)
        if lpa_caps and max(lpa_caps) < min_lpa:
            return False, "low-pay-lpa"
    return True, ""

PREFIX = {"Greenhouse": "gh", "Lever": "lv", "Ashby": "ab", "Workable": "wk", "Smartrecruiters": "sr", "SmartRecruiters": "sr",
          "Recruitee": "rc", "Indeed": "in", "Linkedin": "li", "Naukri": "nk", "Glassdoor": "gd", "Bayt": "by", "HFJobs": "hf", "Inbox": "ib"}

def to_doc(cfg, job, today):
    rt = role_type(job["role"], job.get("jd"))
    yrs = years(job.get("jd"))
    must, good = skills(cfg, job.get("jd", ""))
    pid = PREFIX.get(job["ats"], "xx") + "-" + hashlib.sha1(canon_url(job["url"]).encode()).hexdigest()[:10]
    return pid, dict(
        added=today, company=job["company"].strip(), role=job["role"].strip(), url=job["url"], location=job.get("location", ""),
        workplace=workplace(job), roleType=rt, fit=fit_grade(job, rt, yrs), exp=(f"{yrs[0]}-{yrs[1]} yrs" if yrs and yrs[1] else f"{yrs[0]}+ yrs" if yrs else ""),
        jd=(job.get("jd") or "")[:20000], mustHave=must, goodToHave=good, source=f"Auto: {job['ats']}",
        applyType="Company site" if job["ats"] in ("Greenhouse", "Lever", "Ashby", "Workable", "SmartRecruiters", "Recruitee") else job["ats"],
        status="shortlisted", notes=f"Found by the morning pipeline {today}. Posted: {str(job.get('posted') or '')[:10] or 'unknown'}.")

def build(cfg, raw, tracker, today=None):
    today = today or dt.date.today().isoformat()
    seen_urls = {canon_url(t.get("url")) for t in tracker}
    seen_keys = {key(t.get("company"), t.get("role")) for t in tracker}
    new, skipped, batch_urls, batch_keys = {}, [], set(), set()
    for j in raw:
        if not j.get("role") or not j.get("url"): continue
        ok, why = is_fit(cfg, j)
        if not ok: skipped.append((why, j["company"], j["role"])); continue
        cu, k = canon_url(j["url"]), key(j["company"], j["role"])
        if cu in seen_urls or k in seen_keys: skipped.append(("already-in-tracker", j["company"], j["role"])); continue
        if cu in batch_urls or k in batch_keys: continue
        batch_urls.add(cu); batch_keys.add(k)
        pid, doc = to_doc(cfg, j, today)
        new[pid] = doc
    return new, skipped


def merge_recent_jobs(old_payload, new_jobs, today=None, keep_days=14):
    """Merge new jobs into a rolling keep_days archive so multi-day/weekly reviews don't lose past days."""
    today = today or dt.date.today().isoformat()
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=max(1, keep_days) - 1)).isoformat()
    old_jobs = old_payload.get("jobs") if isinstance(old_payload, dict) else {}
    combined = {}
    for src in (old_jobs if isinstance(old_jobs, dict) else {}), (new_jobs or {}):
        for pid, job in src.items():
            if not isinstance(job, dict):
                continue
            added = str(job.get("added") or today)[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", added) and added >= cutoff:
                combined[pid] = job
    return {"date": today, "window_days": keep_days, "new_count": len(combined), "jobs": combined}
