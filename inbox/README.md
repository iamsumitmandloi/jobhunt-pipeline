# GitHub Inbox (`inbox/`)

Place discovered private-sector Flutter leads here (either inside `inbox/flutter_leads.json` or as a dated file like `inbox/2026-12-31.json`) instead of publishing them to Job Radar or writing directly to Firestore.

## Accepted JSON format

```json
{
 "version": 1,
 "leads": [
  {
   "company": "Acme Fintech",
   "role": "Senior Flutter Developer",
   "url": "https://acme.example/careers/flutter",
   "location": "Bengaluru, India",
   "workplace": "remote",
   "posted": "2026-12-31",
   "jd": "4+ years Flutter, Dart, platform channels, 20-28 LPA."
  }
 ]
}
```

- Pushing to `inbox/*.json` triggers `.github/workflows/inbox-ingest.yml`, which validates the JSON through `normalize.build()` (`min_years`, `min_lpa`, `require_keyword`, deduplication) and updates `data/new_jobs.json`, `data/recent_jobs.json`, and `data/seen_urls.json` automatically without touching `inbox/` files.
- Entries with `"track": "Government"` are skipped automatically; Job Radar fields (`organization`, `apply`, `source`, `mode`, `experience`, `evidence`, `seen`) are also accepted cleanly.
