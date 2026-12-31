import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import inbox  # noqa: E402
import run  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


class InboxPipelineTests(unittest.TestCase):
    def test_fetch_inbox_accepts_multiple_shapes_and_excludes_government(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "flutter_leads.json").write_text(json.dumps({
                "version": 1,
                "leads": [
                    {
                        "company": "Devsig Technologies",
                        "role": "Senior Flutter / Android Developer",
                        "url": "https://devsig.com/careers.html",
                        "location": "India",
                        "workplace": "Remote",
                        "posted": "2026-12-24",
                        "jd": "3+ years Flutter and native Kotlin.",
                    },
                    {
                        "track": "Government",
                        "organization": "ISRO",
                        "role": "Scientist SC",
                        "source": "https://www.isro.gov.in/Careers.html",
                    },
                ],
            }), encoding="utf-8")
            (p / "radar_export.json").write_text(json.dumps({
                "version": 1,
                "workflow": "Private IT Job Radar",
                "runId": "r-1",
                "jobs": [
                    {
                        "track": "Flutter",
                        "organization": "Scapia",
                        "role": "Staff Flutter Engineer",
                        "location": "Bengaluru, India",
                        "mode": "Hybrid",
                        "apply": "https://scapia.example/apply",
                        "source": "https://scapia.example/source",
                        "experience": "5+ years Flutter & Dart",
                        "evidence": "28-35 LPA fintech mobile role.",
                        "posted": "2026-12-30",
                    },
                ],
            }), encoding="utf-8")
            (p / "bad.json").write_text("{not valid json", encoding="utf-8")

            log = []
            items = inbox.fetch_inbox(str(p), log)
            self.assertEqual(len(items), 2)
            by_co = {it["company"]: it for it in items}
            self.assertEqual(by_co["Devsig Technologies"]["workplace"], "remote")
            self.assertEqual(by_co["Scapia"]["workplace"], "hybrid")
            self.assertEqual(by_co["Scapia"]["url"], "https://scapia.example/apply")
            self.assertIn("5+ years Flutter & Dart", by_co["Scapia"]["jd"])
            self.assertTrue(any("bad.json: error" in line for line in log))

    def test_run_main_end_to_end_preserves_existing_feeds_filters_and_dedupes(self):
        today = dt.date.today().isoformat()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "config.json").write_text((REPO_ROOT / "config.json").read_text(encoding="utf-8"), encoding="utf-8")
            (root / "companies.json").write_text((REPO_ROOT / "companies.json").read_text(encoding="utf-8"), encoding="utf-8")
            data_dir = root / "data"
            inbox_dir = root / "inbox"
            data_dir.mkdir()
            inbox_dir.mkdir()

            existing_job = {
                "added": today,
                "company": "ExistingCo",
                "role": "Senior Flutter Developer",
                "url": "https://existing.example/jobs/1",
                "location": "Bengaluru, India",
                "workplace": "remote",
                "roleType": "flutter",
                "fit": "A",
                "exp": "5+ yrs",
                "jd": "5+ years Flutter",
                "mustHave": ["Flutter"],
                "goodToHave": [],
                "source": "Auto: Greenhouse",
                "applyType": "Company site",
                "status": "shortlisted",
                "notes": "Existing seeded job.",
            }
            (data_dir / "new_jobs.json").write_text(json.dumps({
                "date": today,
                "runs": 1,
                "raw_count": 10,
                "new_count": 1,
                "jobs": {"gh-seed1": existing_job},
            }), encoding="utf-8")
            (data_dir / "recent_jobs.json").write_text(json.dumps({
                "date": today,
                "window_days": 14,
                "new_count": 1,
                "jobs": {"gh-seed1": existing_job},
            }), encoding="utf-8")
            (data_dir / "seen_urls.json").write_text(json.dumps([
                "https://existing.example/jobs/1",
                "https://already-seen.example/flutter",
            ]), encoding="utf-8")

            (inbox_dir / "flutter_leads.json").write_text(json.dumps({
                "version": 1,
                "leads": [
                    {
                        "company": "Devsig Technologies",
                        "role": "Senior Flutter / Android Developer",
                        "url": "https://devsig.com/careers.html",
                        "location": "India",
                        "workplace": "Remote",
                        "posted": "2026-12-24",
                        "jd": "3+ years Flutter and native Kotlin platform channels.",
                    },
                    {
                        "company": "LowPayCo",
                        "role": "Flutter Developer",
                        "url": "https://lowpay.example/flutter",
                        "location": "Mumbai, India",
                        "jd": "4+ years Flutter Dart. Salary 8-12 LPA.",
                    },
                    {
                        "company": "DupSeenCo",
                        "role": "Flutter Engineer",
                        "url": "https://already-seen.example/flutter",
                        "location": "Pune, India",
                        "jd": "5+ years Flutter Dart.",
                    },
                    {
                        "track": "Government",
                        "organization": "SBI",
                        "role": "Specialist Cadre Officer",
                        "url": "https://sbi.bank.in/sco",
                    },
                ],
            }), encoding="utf-8")

            rc1 = run.main(["--root", td, "--no-boards", "--no-ats", "--no-hf"])
            self.assertEqual(rc1, 0)

            new_payload = json.loads((data_dir / "new_jobs.json").read_text(encoding="utf-8"))
            recent_payload = json.loads((data_dir / "recent_jobs.json").read_text(encoding="utf-8"))
            seen_urls = json.loads((data_dir / "seen_urls.json").read_text(encoding="utf-8"))
            run_log = (data_dir / "run_log.txt").read_text(encoding="utf-8")

            self.assertEqual(new_payload["date"], today)
            self.assertEqual(new_payload["runs"], 2)
            self.assertEqual(new_payload["new_count"], 2)
            self.assertIn("gh-seed1", new_payload["jobs"])
            inbox_ids = [k for k in new_payload["jobs"] if k.startswith("ib-")]
            self.assertEqual(len(inbox_ids), 1)
            doc = new_payload["jobs"][inbox_ids[0]]
            self.assertEqual(doc["company"], "Devsig Technologies")
            self.assertEqual(doc["source"], "Auto: Inbox")
            self.assertEqual(doc["workplace"], "remote")
            self.assertIn("https://devsig.com/careers.html", seen_urls)
            self.assertEqual(recent_payload["window_days"], 14)
            self.assertEqual(recent_payload["new_count"], 2)
            self.assertIn("inbox/flutter_leads.json: 3/4 Flutter leads", run_log)

            # Second run should dedupe cleanly via seen_urls.json without mutating inbox
            rc2 = run.main(["--root", td, "--no-boards", "--no-ats", "--no-hf"])
            self.assertEqual(rc2, 0)
            new_payload_2 = json.loads((data_dir / "new_jobs.json").read_text(encoding="utf-8"))
            self.assertEqual(new_payload_2["new_count"], 2)


if __name__ == "__main__":
    unittest.main()
