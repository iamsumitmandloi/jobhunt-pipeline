import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import boards  # noqa: E402
import normalize  # noqa: E402
import sync_firestore as sf  # noqa: E402


class SyncFirestoreTests(unittest.TestCase):
    def test_sanitize_enforces_rules_and_limits(self):
        raw = {
            "role": "  Senior Flutter Developer  ",
            "company": "Acme Fintech",
            "url": "javascript:alert(1)",
            "fit": "B",
            "roleType": "unknown-value",
            "workplace": "Hybrid",
            "jd": "x" * 26000,
            "mustHave": ["Flutter"] * 120,
            "unknownSecretKey": "should-be-dropped",
        }
        doc = sf.sanitize_job_doc(raw, "shortlisted", today="2026-12-30")
        self.assertEqual(doc["role"], "Senior Flutter Developer")
        self.assertEqual(doc["url"], "")
        self.assertEqual(doc["roleType"], "other")
        self.assertEqual(len(doc["jd"]), 24000)
        self.assertEqual(len(doc["mustHave"]), 100)
        self.assertNotIn("unknownSecretKey", doc)
        self.assertTrue(set(doc.keys()).issubset(sf.ALLOWED_KEYS))

        skipped_doc = sf.sanitize_job_doc(
            {"role": "Eng", "company": "Co", "fit": "C", "url": "https://example.com/j"},
            "skipped",
            today="2026-12-30",
        )
        self.assertEqual(skipped_doc["status"], "skipped")
        self.assertIn("C fit", skipped_doc["skipReason"])

    def test_dedupe_matches_id_url_and_company_role(self):
        existing = [
            {"id": "li-1", "url": "https://www.linkedin.com/jobs/view/999/?trk=abc", "company": "Zensar Technologies Pvt Ltd", "role": "Senior Flutter Developer"},
        ]
        raw_jobs = {
            "li-1": {"company": "Other", "role": "Flutter Eng", "url": "https://example.com/1"},
            "li-dup-url": {"company": "Different Co", "role": "Mobile Eng", "url": "https://www.linkedin.com/jobs/view/999/"},
            "nk-dup-key": {"company": "Zensar", "role": "Flutter Developer", "url": "https://www.naukri.com/job/123"},
            "in-fresh": {"company": "Payoneer", "role": "Tech Lead - Mobile", "url": "https://boards.greenhouse.io/payoneer/1"},
        }
        fresh = sf.dedupe_candidates(raw_jobs, existing)
        self.assertEqual([jid for jid, _ in fresh], ["in-fresh"])

    def test_apply_enrichment_handles_c_fit_and_gemini_skip(self):
        c_raw = {"role": "Dev", "company": "Co", "fit": "C"}
        _, act_skip = sf.apply_enrichment(c_raw, None, c_action="skip")
        _, act_ign = sf.apply_enrichment(c_raw, None, c_action="ignore")
        self.assertEqual(act_skip, "skipped")
        self.assertEqual(act_ign, "ignore")

        b_raw = {"role": "Mobile Dev", "company": "Payoneer", "fit": "B"}
        enriched = {
            "fit": "A",
            "salary": "28-35 LPA",
            "match": "Strong fintech & performance fit.",
            "gaps": "No SwiftUI mentioned.",
            "interviewQs": ["How do you keep a tick list at 60 fps?", "Explain isolates."],
            "skip": False,
            "skipReason": "",
        }
        merged, act = sf.apply_enrichment(b_raw, enriched)
        self.assertEqual(act, "shortlisted")
        self.assertEqual(merged["fit"], "A")
        self.assertEqual(merged["salary"], "28-35 LPA")
        self.assertEqual(len(merged["interviewQs"]), 2)

        low_pay = {**enriched, "skip": True, "skipReason": "Listed salary 8 LPA below floor"}
        merged_skip, act2 = sf.apply_enrichment(b_raw, low_pay)
        self.assertEqual(act2, "skipped")
        self.assertIn("8 LPA", merged_skip["skipReason"])

    def test_gemini_client_uses_current_interactions_response_format(self):
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = MagicMock(
            output_text=json.dumps({
                "fit": "A",
                "salary": "",
                "match": "Matches core Flutter & security experience.",
                "gaps": "",
                "interviewQs": ["Explain MethodChannel batching."],
                "skip": False,
                "skipReason": "",
            })
        )
        res = sf.enrich_with_gemini(
            {"role": "Flutter Eng", "company": "Acme", "jd": "Flutter + pinning"},
            "Headline: Senior Flutter Dev",
            api_key="dummy-key",
            model="gemini-helium",
            client=mock_client,
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["fit"], "A")
        kwargs = mock_client.interactions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "gemini-helium")
        self.assertFalse(kwargs["store"])
        self.assertEqual(kwargs["response_format"]["type"], "text")
        self.assertEqual(kwargs["response_format"]["mime_type"], "application/json")

    def test_min_lpa_filter_uses_upper_bound(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text(encoding="utf-8"))
        base = {
            "role": "Senior Flutter Developer",
            "company": "Acme Fintech",
            "location": "Bengaluru, India",
        }
        ok_low, reason_low = normalize.is_fit(cfg, {**base, "jd": "5 years Flutter Dart. CTC 6-10 LPA."})
        self.assertFalse(ok_low)
        self.assertEqual(reason_low, "low-pay-lpa")

        ok_edge, reason_edge = normalize.is_fit(cfg, {**base, "jd": "5 years Flutter Dart. Salary 5-15 LPA."})
        self.assertTrue(ok_edge, reason_edge)

        ok_plain, reason_plain = normalize.is_fit(cfg, {**base, "jd": "5 years Flutter Dart & Firebase."})
        self.assertTrue(ok_plain, reason_plain)

    def test_boards_active_terms_and_circuit_breakers(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text(encoding="utf-8"))
        filtered = boards.active_search_terms(cfg)
        self.assertTrue(any("flutter" in t.lower() for t in filtered))
        self.assertFalse(any(t.lower().startswith(("android", "ios")) for t in filtered))
        self.assertEqual(boards.active_search_terms(cfg, all_terms=True), cfg["search_terms"])

        log_deadline: list[str] = []
        calls_deadline: list[dict] = []
        out_deadline = boards.fetch_boards(
            cfg,
            log_deadline,
            deadline=0,
            scrape_fn=lambda **kw: calls_deadline.append(kw),
            sleep_fn=lambda *_: None,
        )
        self.assertEqual(out_deadline, [])
        self.assertEqual(calls_deadline, [])
        self.assertTrue(any("time budget" in line for line in log_deadline))

        class _FakeEmptyDF:
            attrs = {"errors": "HTTP 429 rate limited"}

            def __len__(self):
                return 0

        li_cfg = {
            **cfg,
            "search_terms": ["flutter developer", "mobile engineer"],
            "jobspy": {
                **cfg["jobspy"],
                "sites": ["linkedin", "indeed"],
                "locations": ["Bengaluru", "Remote"],
            },
        }
        log_429: list[str] = []
        site_calls: list[str] = []

        def fake_scrape(**kw):
            site = kw["site_name"][0]
            site_calls.append(site)
            if site == "linkedin":
                return _FakeEmptyDF()
            df = _FakeEmptyDF()
            df.attrs = {}
            return df

        out_429 = boards.fetch_boards(li_cfg, log_429, scrape_fn=fake_scrape, sleep_fn=lambda *_: None)
        self.assertEqual(out_429, [])
        self.assertEqual(site_calls.count("linkedin"), 3)
        self.assertGreater(site_calls.count("indeed"), 0)
        self.assertTrue(any("3 consecutive 429" in line for line in log_429))

    def test_sync_main_drop_skipped_filters_c_and_gemini_rejects(self):
        payload = {
            "jobs": {
                "b-keep": {"role": "Lead Flutter Dev", "company": "FinCo", "fit": "B", "url": "https://example.com/1"},
                "c-drop": {"role": "Jr Flutter Dev", "company": "SmallCo", "fit": "C", "url": "https://example.com/2"},
                "b-gem-drop": {"role": "React Native Dev", "company": "OtherCo", "fit": "B", "url": "https://example.com/3"},
            }
        }
        mock_fs = MagicMock()
        mock_fs.collection.return_value.document.return_value.collection.return_value.stream.return_value = []
        mock_fs.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = MagicMock(exists=False)
        captured_ops: list[tuple[str, dict]] = []

        def fake_commit(_client, ops):
            for doc_ref, data in ops:
                captured_ops.append((doc_ref, data))
            return len(ops)

        def fake_enrich(raw, *_args, **_kwargs):
            if raw["company"] == "OtherCo":
                return {
                    "fit": "C",
                    "salary": "8 LPA",
                    "match": "",
                    "gaps": "No Flutter",
                    "interviewQs": [],
                    "skip": True,
                    "skipReason": "Low pay 8 LPA and non-Flutter",
                }
            return {
                "fit": "A",
                "salary": "30 LPA",
                "match": "Strong match",
                "gaps": "",
                "interviewQs": ["How do isolates work?"],
                "skip": False,
                "skipReason": "",
            }

        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "new_jobs.json"
            inp.write_text(json.dumps(payload), encoding="utf-8")
            with patch.dict(
                os.environ,
                {"FIREBASE_UID": "uid-1", "GEMINI_API_KEY": "k-1", "FIRESTORE_EMULATOR_HOST": "127.0.0.1:8080"},
                clear=False,
            ), \
                 patch.object(sf, "init_firestore_client", return_value=mock_fs), \
                 patch.object(sf, "commit_batches", side_effect=fake_commit), \
                 patch.object(sf, "enrich_with_gemini", side_effect=fake_enrich):
                rc = sf.main(["--push", "--input", str(inp), "--c-action", "ignore", "--drop-skipped"])

        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_ops), 1)
        self.assertEqual(captured_ops[0][1]["company"], "FinCo")
        self.assertEqual(captured_ops[0][1]["status"], "shortlisted")

    def test_merge_recent_jobs_keeps_rolling_14_day_window(self):
        old_payload = {
            "jobs": {
                "old-1": {"added": "2026-12-10", "company": "TooOld", "role": "Flutter"},
                "recent-1": {"added": "2026-12-20", "company": "YesterdayCo", "role": "Senior Flutter"},
                "overlap": {"added": "2026-12-29", "company": "FirstCo", "role": "Flutter"},
            }
        }
        today_jobs = {
            "overlap": {"added": "2026-12-30", "company": "FirstCo", "role": "Flutter", "fit": "A"},
            "fresh-1": {"added": "2026-12-30", "company": "FreshCo", "role": "Lead Flutter"},
        }
        out = normalize.merge_recent_jobs(old_payload, today_jobs, today="2026-12-30", keep_days=14)
        self.assertEqual(out["date"], "2026-12-30")
        self.assertEqual(out["window_days"], 14)
        self.assertEqual(out["new_count"], 3)
        self.assertNotIn("old-1", out["jobs"])
        self.assertIn("recent-1", out["jobs"])
        self.assertIn("fresh-1", out["jobs"])
        self.assertEqual(out["jobs"]["overlap"]["added"], "2026-12-30")

    def test_sync_main_jobs_only_strips_topics_and_gemini(self):
        payload = {
            "jobs": {
                "b-keep": {
                    "role": "Lead Flutter Dev",
                    "company": "FinCo",
                    "fit": "B",
                    "url": "https://example.com/1",
                    "jd": "Build high-throughput Flutter apps.",
                    "mustHave": ["Flutter", "SomeNewNoiseTag"],
                    "goodToHave": ["GraphQL"],
                    "interviewQs": ["Shitty question?"],
                    "match": "Old match",
                    "gaps": "Old gaps",
                },
                "c-drop": {"role": "Jr Dev", "company": "SmallCo", "fit": "C", "url": "https://example.com/2"},
            }
        }
        mock_fs = MagicMock()
        mock_fs.collection.return_value.document.return_value.collection.return_value.stream.return_value = []
        captured_ops: list[tuple[str, dict]] = []

        def fake_commit(_client, ops):
            for doc_ref, data in ops:
                captured_ops.append((doc_ref, data))
            return len(ops)

        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "recent_jobs.json"
            inp.write_text(json.dumps(payload), encoding="utf-8")
            with patch.dict(
                os.environ,
                {"FIREBASE_UID": "uid-1", "GEMINI_API_KEY": "k-1", "FIRESTORE_EMULATOR_HOST": "127.0.0.1:8080"},
                clear=False,
            ), \
                 patch.object(sf, "init_firestore_client", return_value=mock_fs), \
                 patch.object(sf, "commit_batches", side_effect=fake_commit), \
                 patch.object(sf, "enrich_with_gemini") as mock_enrich:
                rc = sf.main(["--push", "--input", str(inp), "--c-action", "ignore", "--drop-skipped", "--jobs-only"])

        self.assertEqual(rc, 0)
        mock_enrich.assert_not_called()
        self.assertEqual(len(captured_ops), 1)
        doc = captured_ops[0][1]
        self.assertEqual(doc["company"], "FinCo")
        self.assertIn("Build high-throughput Flutter apps.", doc["jd"])
        self.assertEqual(doc["mustHave"], [])
        self.assertEqual(doc["goodToHave"], [])
        self.assertNotIn("interviewQs", doc)
        self.assertNotIn("match", doc)
        self.assertNotIn("gaps", doc)


if __name__ == "__main__":
    unittest.main()
