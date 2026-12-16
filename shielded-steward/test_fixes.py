"""The auto-fix tests mock GitHub and never create remote branches or PRs."""

import json
import tempfile
import unittest
from datetime import date, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import fixes as f
import steward as s

REPOS = {"10": {"name": "new-name", "archived": False}}
SOURCE = "[Project](https://github.com/ShieldedLabs/old-name)"
NEW = "https://github.com/ShieldedLabs/new-name"
CHANGE = {"https://github.com/ShieldedLabs/old-name": NEW}


class AutoFixTests(unittest.TestCase):
    @patch("steward.fetch")
    def test_public_rename_only(self, get):
        repo = dict(id=10, full_name="ShieldedLabs/new-name", owner={"login": s.ORG},
                    private=False, visibility="public")
        get.return_value = json.dumps(repo)
        self.assertEqual(f.plan(SOURCE, REPOS), CHANGE)
        self.assertEqual(f.plan(SOURCE, {"10": dict(REPOS["10"], archived=True)}), {})
        for changes in ({"private": True}, {"id": 20}, {"owner": {"login": "elsewhere"}},
                        {"full_name": "another/new-name"}, {"visibility": "internal"}):
            get.return_value = json.dumps(dict(repo, **changes))
            self.assertFalse(f.plan(SOURCE, REPOS))

    @patch("steward.fetch", return_value=True)
    def test_https_only_on_verified_official_destination(self, get):
        source = "[Fees](http://shieldedlabs.net/fees/) [Random](http://example.org/)"
        self.assertEqual(f.plan(source, REPOS), {"http://shieldedlabs.net/fees/": "https://shieldedlabs.net/fees/"})
        get.assert_called_once_with("https://shieldedlabs.net/fees/", probe=True)
        get.side_effect = s.Incomplete
        self.assertFalse(f.plan(source, REPOS))

    @patch("fixes.run")
    @patch("fixes.api")
    def test_no_write_if_empty_closed_or_overlapping(self, api, run):
        f.propose(SOURCE, {})
        api.assert_not_called()
        api.side_effect = [[{"state": "closed"}], [], [{"number": 5}], [{"filename": "profile/README.md"}]]
        f.propose(SOURCE, CHANGE)
        f.propose(SOURCE, CHANGE)
        run.assert_not_called()
        self.assertTrue(all(len(call.args) == 1 for call in api.call_args_list))

    @patch("fixes.run")
    @patch("fixes.api")
    def test_one_review_no_approval_or_merge(self, api, run):
        api.side_effect = [[], [], {"sha": "abc"}, {"number": 5}, {}]
        run.side_effect = ["abc", "", "", "", ""]
        with tempfile.TemporaryDirectory() as tmp, patch.object(f, "PROFILE", Path(tmp) / "README.md"):
            f.propose(SOURCE, CHANGE)
            self.assertEqual(f.PROFILE.read_text(), f"[Project]({NEW})")
        writes = [call.args for call in api.call_args_list if len(call.args) > 1]
        self.assertEqual([path for path, _ in writes], ["pulls", "pulls/5/requested_reviewers"])
        self.assertEqual(writes[1][1], {"reviewers": ["aphelionz"]})
        push = [c.args for c in run.call_args_list if c.args[1] == "push"]
        self.assertEqual(len(push), 1)
        self.assertTrue(push[0][-1].startswith("HEAD:refs/heads/shielded-steward/links-"))


class ActivityTests(unittest.TestCase):
    def test_late_run_keeps_the_tuesday_label_and_actual_utc_date(self):
        self.assertEqual(s.ZONE, timezone.utc)
        report, state = s.render(date(2026, 12, 16), {}, {}, {}, set(), (0, 0, 0, 0), [])
        self.assertEqual(report.splitlines()[0], "# Shielded Steward · 2026-12-15")
        self.assertIn("2026-12-16 UTC", report)
        self.assertEqual(state["date"], "2026-12-16")

    def test_reporting_week(self):
        tuesday = date(2026, 12, 15)
        self.assertEqual(s.cutoff(tuesday + timedelta(days=6)), tuesday)
        self.assertEqual(s.cutoff(tuesday + timedelta(days=7)), tuesday + timedelta(days=7))

    @patch("steward.fetch")
    def test_verified_public_activity(self, fetch):
        item = {"repository_url": "https://api.github.com/repos/ShieldedLabs/new-name", "number": 5}
        fetch.return_value = json.dumps(dict(incomplete_results=False, total_count=1, items=[item]))
        lines = s.activity(date(2026, 12, 15), REPOS)
        self.assertIn("2026-12-08 to 2026-12-14", lines[0])
        self.assertIn("2026-12-08T00%3A00%3A00Z..2026-12-14T23%3A59%3A59Z", lines[-2])
        self.assertIn("(UTC)", lines[0])
        self.assertIn("| 1 | 1 | 1 | 1 |", lines[-3])
        self.assertEqual(fetch.call_count, 4)

    @patch("steward.fetch")
    def test_incomplete_search_never_becomes_zero(self, fetch):
        for partial, count in ((True, 0), (False, 1), (False, 1001)):
            fetch.return_value = json.dumps(dict(incomplete_results=partial, total_count=count, items=[]))
            with self.assertRaises(s.Incomplete):
                s.activity(date(2026, 12, 15), REPOS)
