"""Morning run: fetch boards + ATS feeds + GitHub inbox, filter, dedupe against tracker export, write data/new_jobs.json.
Usage: python src/run.py [--tracker data/tracker_export.json] [--no-boards] [--no-ats] [--no-hf] [--no-inbox] [--time-budget SEC]"""
import json, sys, os, time, argparse, datetime as dt
sys.path.insert(0, os.path.dirname(__file__))
from normalize import build, merge_recent_jobs
from inbox import fetch_inbox


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError:
        return default


def _dump_json(path, data, indent=None):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=indent)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracker", default="data/tracker_export.json")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--inbox-dir", default=None)
    ap.add_argument("--no-boards", action="store_true"); ap.add_argument("--no-ats", action="store_true")
    ap.add_argument("--no-hf", action="store_true"); ap.add_argument("--no-inbox", action="store_true")
    ap.add_argument("--all-terms", action="store_true")
    ap.add_argument("--time-budget", type=int, default=1080, help="Max fetch wall time in seconds (0 disables)")
    a = ap.parse_args(argv)
    deadline = time.monotonic() + a.time_budget if a.time_budget > 0 else None
    root = os.path.abspath(a.root)
    cfg = _load_json(os.path.join(root, "config.json"), {})
    companies = _load_json(os.path.join(root, "companies.json"), {})
    tracker_path = a.tracker if os.path.isabs(a.tracker) else os.path.join(root, a.tracker)
    tracker = _load_json(tracker_path, [])
    prev = os.path.join(root, "data", "seen_urls.json")
    seen_prev = _load_json(prev, [])
    tracker = tracker + [{"url": u} for u in seen_prev]

    log, raw = [], []
    if not a.no_ats:
        from ats import fetch_all, fill_smartrecruiters_jd
        jobs, dead = fetch_all(companies, log)
        raw += [fill_smartrecruiters_jd(j) if j["ats"] == "SmartRecruiters" else j for j in jobs]
        for ats, slug in dead:  # drop guessed slugs that 404
            companies[ats] = [b for b in companies[ats] if not (b["slug"] == slug and b.get("src") == "guess")]
        _dump_json(os.path.join(root, "companies.json"), companies, indent=1)
    if not a.no_boards:
        from boards import fetch_boards
        raw += fetch_boards(cfg, log, deadline=deadline, all_terms=a.all_terms)
    if not a.no_hf:
        from hf_dataset import fetch_hf
        raw += fetch_hf(cfg, log, deadline=deadline)
    if not a.no_inbox:
        inbox_dir = a.inbox_dir or os.path.join(root, "inbox")
        raw += fetch_inbox(inbox_dir, log)

    new, skipped = build(cfg, raw, tracker)
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    today = dt.date.today().isoformat()
    out_path = os.path.join(root, "data", "new_jobs.json")
    # A second run on the same day adds to that day's list instead of replacing it.
    merged, raw_total, runs = dict(new), len(raw), 1
    old = _load_json(out_path, {})
    if isinstance(old, dict) and old.get("date") == today:
        merged = {**old.get("jobs", {}), **new}
        raw_total += old.get("raw_count", 0)
        runs += old.get("runs", 1)
    _dump_json(out_path, {"date": today, "runs": runs, "raw_count": raw_total, "new_count": len(merged), "jobs": merged}, indent=1)
    recent_path = os.path.join(root, "data", "recent_jobs.json")
    recent_old = _load_json(recent_path, {})
    recent_payload = merge_recent_jobs(recent_old, merged, today=today, keep_days=14)
    _dump_json(recent_path, recent_payload, indent=1)
    _dump_json(prev, sorted(set(seen_prev) | {d["url"] for d in new.values()}))
    with open(os.path.join(root, "data", "run_log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(log + [f"raw={len(raw)} new={len(new)} skipped={len(skipped)}"]))
    print(f"raw={len(raw)} new={len(new)} skipped={len(skipped)} today_total={len(merged)} runs={runs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
