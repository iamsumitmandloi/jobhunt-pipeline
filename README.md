# jobhunt-pipeline

Free, open-source daily fetch of Flutter / Android / iOS / mobile job postings (India + remote).

Runs every morning at 05:45 IST in GitHub Actions and writes `data/new_jobs.json`.

## Sources
- [JobSpy](https://github.com/speedyapply/JobSpy) (MIT): Indeed, LinkedIn public guest listings (no login), Naukri.
- Company career sites via public ATS feeds listed in `companies.json`: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee.
- The free [feder-cr/jobs](https://huggingface.co/datasets/feder-cr/jobs) dataset on Hugging Face (newest chunks only). Turn off with `hf_dataset.enabled: false` or `--no-hf`.

`require_keyword` in `config.json` keeps only jobs whose title or description mentions Flutter. Set it to `""` to include native-only roles.

## What it does
1. Pulls postings from every source above.
2. Keeps mobile roles only (title, location, years-of-experience filters in `config.json`).
3. Extracts must-have / good-to-have skills from each JD and grades the fit A/B/C.
4. Skips anything already seen in earlier runs (`data/seen_urls.json`).
5. Commits `data/new_jobs.json` and `data/run_log.txt`.

## Add a company
Append `{"slug": "<board name>", "src": "seen"}` under its ATS in `companies.json`. Entries marked `guess` are dropped automatically if the board returns 404.

## Run locally
```
pip install python-jobspy requests pandas pyarrow
python src/run.py            # add --no-boards or --no-ats to skip a part
```
