"""Read public ATS job boards. Endpoints:
- Greenhouse  GET boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true  (no auth, per Greenhouse docs)
- Lever       GET api.lever.co/v0/postings/{slug}?mode=json                    (no auth; may return HTML, so check type)
- Ashby       GET api.ashbyhq.com/posting-api/job-board/{slug}                 (per Ashby docs)
- Workable    GET apply.workable.com/api/v1/widget/accounts/{slug}?details=true  (widget feed, not checked on Workable docs)
- SmartRecruiters GET api.smartrecruiters.com/v1/companies/{slug}/postings   (docs now mention API keys; may fail)
- Recruitee   GET {slug}.recruitee.com/api/offers/                           (not checked on Recruitee docs)
"""
import html, re, time, json
import requests

UA = {"User-Agent": "jobhunt-pipeline/1.0 (personal job search)"}
TIMEOUT = 25

def strip_html(s):
    s = html.unescape(s or "")
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "- ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()

def _get(url, **kw):
    r = requests.get(url, headers=UA, timeout=TIMEOUT, **kw)
    if r.status_code == 404:
        raise LookupError("404")
    r.raise_for_status()
    if "json" not in r.headers.get("content-type", ""):
        time.sleep(2); r = requests.get(url, headers=UA, timeout=TIMEOUT, **kw); r.raise_for_status()
    return r.json()

def greenhouse(slug, eu=False):
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})
    for j in data.get("jobs", []):
        yield dict(company=j.get("company_name") or slug, role=j.get("title", ""), url=j.get("absolute_url", ""),
                   location=(j.get("location") or {}).get("name", ""), jd=strip_html(j.get("content", "")),
                   posted=j.get("first_published") or j.get("updated_at"), ats="Greenhouse")

def lever(slug, eu=False):
    data = _get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    for j in data:
        cat = j.get("categories") or {}
        lists = "\n".join(f"{l.get('text','')}\n{strip_html(l.get('content',''))}" for l in j.get("lists", []))
        jd = "\n".join(x for x in [j.get("descriptionPlain", ""), lists, j.get("additionalPlain", "")] if x)
        yield dict(company=slug, role=j.get("text", ""), url=j.get("hostedUrl", ""), location=cat.get("location", ""),
                   workplace=j.get("workplaceType", ""), jd=jd,
                   posted=time.strftime("%Y-%m-%d", time.gmtime(j["createdAt"] / 1000)) if j.get("createdAt") else None, ats="Lever")

def ashby(slug, eu=False):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    for j in data.get("jobs", []):
        if j.get("isListed") is False: continue
        yield dict(company=slug, role=j.get("title", ""), url=j.get("jobUrl", ""), location=j.get("location", ""),
                   workplace=(j.get("workplaceType") or "").lower(), jd=j.get("descriptionPlain", ""),
                   posted=j.get("publishedAt"), ats="Ashby")

def workable(slug, eu=False):
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", params={"details": "true"})
    for j in data.get("jobs", []):
        loc = ", ".join(x for x in [j.get("city"), j.get("country")] if x)
        yield dict(company=data.get("name") or slug, role=j.get("title", ""), url=j.get("url") or j.get("application_url", ""),
                   location=loc, workplace="remote" if j.get("telecommuting") else "", jd=strip_html(j.get("description", "")),
                   posted=j.get("published_on") or j.get("created_at"), ats="Workable")

def smartrecruiters(slug, eu=False):
    data = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100})
    for j in data.get("content", []):
        loc = j.get("location") or {}
        yield dict(company=(j.get("company") or {}).get("name") or slug, role=j.get("name", ""),
                   url=f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}", location=", ".join(x for x in [loc.get("city"), loc.get("country")] if x),
                   workplace="remote" if loc.get("remote") else "", jd="", posted=j.get("releasedDate"), ats="SmartRecruiters",
                   _detail=j.get("ref"))

def recruitee(slug, eu=False):
    data = _get(f"https://{slug}.recruitee.com/api/offers/")
    for j in data.get("offers", []):
        yield dict(company=j.get("company_name") or slug, role=j.get("title", ""), url=j.get("careers_url", ""),
                   location=j.get("location", ""), workplace="remote" if j.get("remote") else "",
                   jd=strip_html((j.get("description") or "") + "\n" + (j.get("requirements") or "")), posted=j.get("published_at"), ats="Recruitee")

FETCHERS = dict(greenhouse=greenhouse, lever=lever, ashby=ashby, workable=workable, smartrecruiters=smartrecruiters, recruitee=recruitee)

def fill_smartrecruiters_jd(job):
    ref = job.pop("_detail", None)
    if ref and not job.get("jd"):
        try:
            d = _get(ref); sec = (d.get("jobAd") or {}).get("sections") or {}
            job["jd"] = "\n\n".join(strip_html((sec.get(k) or {}).get("text", "")) for k in ("jobDescription", "qualifications", "additionalInformation"))
        except Exception:
            pass
    return job

def fetch_all(companies, log):
    out, dead = [], []
    for ats, boards in companies.items():
        if ats.startswith("_"): continue
        fn = FETCHERS[ats]
        for b in boards:
            try:
                jobs = list(fn(b["slug"], b.get("eu", False)))
                log.append(f"{ats}/{b['slug']}: {len(jobs)}")
                out.extend(jobs)
            except LookupError:
                dead.append((ats, b["slug"])); log.append(f"{ats}/{b['slug']}: 404")
            except Exception as e:
                log.append(f"{ats}/{b['slug']}: error {type(e).__name__}")
            time.sleep(0.5)
    return out, dead
