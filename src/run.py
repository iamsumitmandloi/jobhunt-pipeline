"""Morning run: fetch boards + ATS feeds, filter, dedupe against tracker export, write data/new_jobs.json.
Usage: python src/run.py [--tracker data/tracker_export.json] [--no-boards] [--no-ats] [--no-hf]"""
import json, sys, os, argparse, datetime as dt
sys.path.insert(0, os.path.dirname(__file__))
from normalize import build
from ats import fetch_all, fill_smartrecruiters_jd

ap = argparse.ArgumentParser()
ap.add_argument("--tracker", default="data/tracker_export.json")
ap.add_argument("--no-boards", action="store_true"); ap.add_argument("--no-ats", action="store_true")
ap.add_argument("--no-hf", action="store_true")
a = ap.parse_args()
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
cfg = json.load(open(os.path.join(root, "config.json")))
companies = json.load(open(os.path.join(root, "companies.json")))
tracker = json.load(open(a.tracker)) if os.path.exists(a.tracker) else []
prev = os.path.join(root, "data", "seen_urls.json")
seen_prev = json.load(open(prev)) if os.path.exists(prev) else []
tracker = tracker + [{"url": u} for u in seen_prev]

log, raw = [], []
if not a.no_ats:
    jobs, dead = fetch_all(companies, log)
    raw += [fill_smartrecruiters_jd(j) if j["ats"] == "SmartRecruiters" else j for j in jobs]
    for ats, slug in dead:  # drop guessed slugs that 404
        companies[ats] = [b for b in companies[ats] if not (b["slug"] == slug and b.get("src") == "guess")]
    json.dump(companies, open(os.path.join(root, "companies.json"), "w"), indent=1)
if not a.no_boards:
    from boards import fetch_boards
    raw += fetch_boards(cfg, log)
if not a.no_hf:
    from hf_dataset import fetch_hf
    raw += fetch_hf(cfg, log)

new, skipped = build(cfg, raw, tracker)
os.makedirs(os.path.join(root, "data"), exist_ok=True)
today = dt.date.today().isoformat()
out_path = os.path.join(root, "data", "new_jobs.json")
# A second run on the same day adds to that day's list instead of replacing it.
merged, raw_total, runs = dict(new), len(raw), 1
if os.path.exists(out_path):
    try:
        old = json.load(open(out_path))
    except ValueError:
        old = {}
    if old.get("date") == today:
        merged = {**old.get("jobs", {}), **new}
        raw_total += old.get("raw_count", 0)
        runs += old.get("runs", 1)
json.dump({"date": today, "runs": runs, "raw_count": raw_total, "new_count": len(merged), "jobs": merged}, open(out_path, "w"), indent=1)
json.dump(sorted(set(seen_prev) | {d["url"] for d in new.values()}), open(prev, "w"))
open(os.path.join(root, "data", "run_log.txt"), "w").write("\n".join(log + [f"raw={len(raw)} new={len(new)} skipped={len(skipped)}"]))
print(f"raw={len(raw)} new={len(new)} skipped={len(skipped)} today_total={len(merged)} runs={runs}")
