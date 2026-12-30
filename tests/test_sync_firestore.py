import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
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


if __name__ == "__main__":
    unittest.main()
