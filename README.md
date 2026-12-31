# jobhunt-pipeline

Free, open-source daily fetch of Flutter / Android / iOS / mobile job postings (India + remote).

Runs every morning at 05:45 IST in GitHub Actions and writes `data/new_jobs.json` (today's matches) plus `data/recent_jobs.json` (a rolling 14-day window for weekly reviews).

## Sources
- [JobSpy](https://github.com/speedyapply/JobSpy) (MIT): Indeed, LinkedIn public guest listings (no login), Naukri.
- Company career sites via public ATS feeds listed in `companies.json`: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee.
- The free [feder-cr/jobs](https://huggingface.co/datasets/feder-cr/jobs) dataset on Hugging Face (newest chunks only). Turn off with `hf_dataset.enabled: false` or `--no-hf`.
- GitHub Inbox (`inbox/*.json`, e.g. [`inbox/flutter_leads.json`](inbox/flutter_leads.json)): Path A curated Flutter leads pushed via GitHub commits/PRs (`.github/workflows/inbox-ingest.yml` ingests within seconds and feeds `data/new_jobs.json` + `data/recent_jobs.json` cleanly).

`require_keyword` in `config.json` keeps only jobs whose title or description mentions Flutter. Set it to `""` to include native-only roles.

## What it does
1. Pulls postings from every source above (stopping cleanly within `--time-budget 1080` and tripping a LinkedIn `429` breaker after 3 consecutive blocks).
2. Keeps mid-senior mobile roles only (title, location, years-of-experience, and `min_lpa: 15` filters in `config.json`).
3. Extracts candidate skill tags and grades the fit A/B/C.
4. Skips anything already seen in earlier runs (`data/seen_urls.json`).
5. Commits `data/new_jobs.json`, `data/recent_jobs.json`, and `data/run_log.txt` back to GitHub **only** (Actions never writes to Firestore or calls external LLMs).

## Add a company
Append `{"slug": "<board name>", "src": "seen"}` under its ATS in `companies.json`. Entries marked `guess` are dropped automatically if the board returns 404.

## Run locally
```
pip install python-jobspy requests pandas pyarrow
python src/run.py            # add --no-boards or --no-ats to skip a part
python -m unittest discover -s tests
```

## Optional manual / agent sync (`src/sync_firestore.py`)
`morning.yml` stays GitHub-only. When you or an agent intentionally want to inspect and push selected jobs into Firebase Firestore (`sumit-job-hunt`), install `firebase-admin` (and optionally `google-genai`) locally and run:
```
python src/sync_firestore.py --push --input data/recent_jobs.json --c-action ignore --drop-skipped --jobs-only --dry-run
```
- `--jobs-only`: writes job + full JD only (`mustHave: []`, `goodToHave: []`, no `interviewQs` / `match` / `gaps`, no Gemini calls) so `Topics` and `Speak` drill collections remain untouched.
