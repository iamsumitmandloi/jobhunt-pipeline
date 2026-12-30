"""Jobs from the free feder-cr/jobs dataset on Hugging Face (the dataset AIHawk publishes).
Reads library/manifest.json, downloads only the newest parquet chunks, keeps mobile titles
in India or remote, and returns them in the same shape as boards.py."""
import io, re, time, datetime as dt
import requests
import pandas as pd

BASE = "https://huggingface.co/datasets/feder-cr/jobs/resolve/main/library/"
COLS = ["url", "title", "company", "location", "country", "posted_at", "description"]


def _ts(s):
    try:
        return dt.datetime.fromisoformat(str(s)[:26])
    except ValueError:
        return None


def pick_chunks(manifest, hours_old, max_chunks, now=None):
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    cutoff = now - dt.timedelta(hours=hours_old)
    out = []
    for c in manifest.get("chunks", []):
        newest = _ts(c.get("newest"))
        if c.get("titles_only") or newest is None or newest < cutoff:
            continue
        out.append(c["name"])
        if len(out) >= max_chunks:
            break
    return out


def filter_rows(df, cfg, hcfg):
    title_re = re.compile(cfg["title_must_match"], re.I)
    countries = {c.lower() for c in hcfg.get("countries", [])}
    loc_re = re.compile(cfg["location_ok"], re.I)
    keep = df["title"].fillna("").astype(str).map(lambda t: bool(title_re.search(t)))
    df = df[keep]
    kw = cfg.get("require_keyword")
    if kw:
        kw_re = re.compile(kw, re.I)
        text = df["title"].fillna("").astype(str) + " " + df["description"].fillna("").astype(str)
        df = df[text.map(lambda t: bool(kw_re.search(t)))]
    country = df["country"].fillna("").str.lower().str.strip()
    loc = df["location"].fillna("").astype(str)
    in_place = country.isin(countries) | loc.map(lambda t: bool(loc_re.search(t)))
    remote = (loc + " " + df["title"].fillna("")).str.contains(r"\bremote\b", case=False)
    return df[in_place | (remote if hcfg.get("allow_remote_anywhere", True) else False)]


def to_jobs(df):
    out = []
    for r in df.itertuples(index=False):
        g = lambda k: "" if pd.isna(getattr(r, k)) else str(getattr(r, k))
        out.append(dict(company=g("company"), role=g("title"), url=g("url"), board_url=g("url"),
                        location=g("location"), workplace="remote" if re.search(r"\bremote\b", g("location"), re.I) else "",
                        jd=g("description"), posted=g("posted_at"), ats="HFJobs"))
    return out


def build_dir(manifest):
    """Chunks live in library/builds/jobs-YYYYMMDD-HHMMSS/, named after the manifest's built_at."""
    ts = _ts(manifest.get("built_at", ""))
    return f"builds/jobs-{ts:%Y%m%d-%H%M%S}/" if ts else ""


def fetch_hf(cfg, log, session=None, deadline=None):
    hcfg = cfg.get("hf_dataset", {})
    if not hcfg.get("enabled"):
        return []
    if deadline is not None and time.monotonic() >= deadline:
        log.append("hf_dataset: skipped at time budget")
        return []
    s = session or requests.Session()
    try:
        manifest = s.get(BASE + "manifest.json", timeout=60).json()
    except Exception as e:  # network or JSON error: skip this source, keep the run going
        log.append(f"hf_dataset: manifest failed: {e}")
        return []
    names = pick_chunks(manifest, hcfg.get("hours_old", cfg["jobspy"]["hours_old"]), hcfg.get("max_chunks", 3))
    folder = build_dir(manifest)
    jobs = []
    for name in names:
        if deadline is not None and time.monotonic() >= deadline:
            log.append("hf_dataset: stopped at time budget")
            break
        chunk_timeout = 300 if deadline is None else min(180, max(20, int(deadline - time.monotonic())))
        try:
            resp = s.get(BASE + folder + name, timeout=chunk_timeout)
            resp.raise_for_status()
            df = pd.read_parquet(io.BytesIO(resp.content), columns=COLS)
        except Exception as e:
            log.append(f"hf_dataset: {name} failed: {e}")
            continue
        kept = filter_rows(df, cfg, hcfg)
        log.append(f"hf_dataset: {name} rows={len(df)} kept={len(kept)}")
        jobs += to_jobs(kept)
    return jobs
