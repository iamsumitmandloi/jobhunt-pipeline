"""Job boards through JobSpy (open source, MIT): Indeed, LinkedIn (public guest pages, no login), Naukri, Glassdoor, Bayt.
JobSpy's own docs: boards block bursts (LinkedIn 429s, Glassdoor ~2 req/s); Google Jobs is currently unavailable in JobSpy."""
import re, time


def active_search_terms(cfg, all_terms=False):
    terms = list(cfg.get("search_terms") or [])
    kw = str(cfg.get("require_keyword") or "")
    if not all_terms and "flutter" in kw.lower():
        # Skip pure Android/iOS search queries while require_keyword restricts to Flutter.
        return [t for t in terms if not re.match(r"^\s*(android|ios)\b", t, re.I)]
    return terms


def fetch_boards(cfg, log, deadline=None, all_terms=False, scrape_fn=None, sleep_fn=time.sleep):
    if scrape_fn is None:
        from jobspy import scrape_jobs as scrape_fn
    js = cfg["jobspy"]
    terms = active_search_terms(cfg, all_terms=all_terms)
    rows = []
    for site in js["sites"]:
        li_429_streak = 0
        stop_site = False
        for term in terms:
            locs = js["locations"] if site in ("linkedin", "glassdoor", "naukri", "indeed") else ["India"]
            for loc in locs:
                if deadline is not None and time.monotonic() >= deadline:
                    log.append(f"boards: stopped at time budget during {site}")
                    stop_site = True
                    break
                if site == "naukri" and loc == "Remote":
                    continue
                kw = dict(site_name=[site], search_term=term, location=loc, results_wanted=js["results_wanted"],
                          hours_old=js["hours_old"], country_indeed=js["country_indeed"], description_format="markdown")
                if site == "linkedin":
                    kw["linkedin_fetch_description"] = js.get("linkedin_fetch_description", False)
                if loc == "Remote":
                    kw.update(location="India", is_remote=True)
                try:
                    df = scrape_fn(**kw)
                    errs = df.attrs.get("errors") if hasattr(df, "attrs") else None
                    err_str = str(errs or "")
                    log.append(f"{site} '{term}' {loc}: {len(df)}" + (f" errors={errs}" if errs else ""))
                    if len(df):
                        rows.append(df)
                    if site == "linkedin" and "429" in err_str:
                        li_429_streak += 1
                    else:
                        li_429_streak = 0
                except Exception as e:
                    err_msg = str(e)[:120]
                    log.append(f"{site} '{term}' {loc}: error {type(e).__name__}: {err_msg}")
                    if site == "linkedin" and "429" in err_msg:
                        li_429_streak += 1
                if site == "linkedin" and li_429_streak >= 3:
                    log.append("linkedin: stopped remaining queries after 3 consecutive 429 rate-limits")
                    stop_site = True
                    break
                sleep_fn(3 if site in ("linkedin", "glassdoor") else 1)
            if stop_site:
                break
        if deadline is not None and time.monotonic() >= deadline:
            break
    if not rows:
        return []
    import pandas as pd
    df = pd.concat(rows, ignore_index=True).drop_duplicates(subset=["job_url"])
    out = []
    for _, r in df.iterrows():
        def g(k):
            v = r.get(k)
            return "" if v is None or (isinstance(v, float) and pd.isna(v)) else v
        loc = g("location")
        out.append(dict(company=str(g("company")), role=str(g("title")), url=str(g("job_url_direct") or g("job_url")),
                        board_url=str(g("job_url")), location=str(loc), workplace="remote" if g("is_remote") is True else "",
                        jd=str(g("description")), posted=str(g("date_posted")), ats=str(g("site")).capitalize()))
    return out
