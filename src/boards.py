"""Job boards through JobSpy (open source, MIT): Indeed, LinkedIn (public guest pages, no login), Naukri, Glassdoor, Bayt.
JobSpy's own docs: boards block bursts (LinkedIn 429s, Glassdoor ~2 req/s); Google Jobs is currently unavailable in JobSpy."""
import time
import pandas as pd

def fetch_boards(cfg, log):
    from jobspy import scrape_jobs
    js = cfg["jobspy"]
    rows = []
    for site in js["sites"]:
        for term in cfg["search_terms"]:
            locs = js["locations"] if site in ("linkedin", "glassdoor", "naukri", "indeed") else ["India"]
            for loc in locs:
                if site == "naukri" and loc == "Remote":
                    continue
                kw = dict(site_name=[site], search_term=term, location=loc, results_wanted=js["results_wanted"],
                          hours_old=js["hours_old"], country_indeed=js["country_indeed"], description_format="markdown")
                if site == "linkedin":
                    kw["linkedin_fetch_description"] = js.get("linkedin_fetch_description", False)
                if loc == "Remote":
                    kw.update(location="India", is_remote=True)
                try:
                    df = scrape_jobs(**kw)
                    errs = df.attrs.get("errors") if hasattr(df, "attrs") else None
                    log.append(f"{site} '{term}' {loc}: {len(df)}" + (f" errors={errs}" if errs else ""))
                    if len(df):
                        rows.append(df)
                except Exception as e:
                    log.append(f"{site} '{term}' {loc}: error {type(e).__name__}: {str(e)[:120]}")
                time.sleep(3 if site in ("linkedin", "glassdoor") else 1)
    if not rows:
        return []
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
