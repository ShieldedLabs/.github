"""Offline tests for the public collector. No credentials or network required."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import steward as s

TODAY = date(2026, 12, 15)
PROFILE = "[Project](https://shieldedlabs.net/fees/) [Site](https://shieldedlabs.net)"
META = {"name": ".github", "fork": False, "archived": False, "issues": True, "homepage": ""}
RAW = {"name": ".github", "owner": {"login": s.ORG}, "full_name": "ShieldedLabs/.github",
       "id": 8, "visibility": "public", "private": False, "archived": False,
       "fork": False, "has_issues": True}


class InventoryTests(unittest.TestCase):
    @patch("steward.fetch")
    def test_real_pagination_boundary(self, get):
        get.side_effect = [json.dumps(list(range(100))), "[100]"]
        self.assertEqual(list(s.pages("orgs/ShieldedLabs/repos?type=public")), list(range(101)))
        self.assertIn("&page=2", get.call_args.args[0])

    @patch("steward.fetch", return_value='{"public_repos": 1}')
    def test_reject_private_duplicate_or_wrong_owner(self, _):
        for rows in ([dict(RAW, private=True)], [dict(RAW, visibility="internal")],
                     [RAW, RAW], [dict(RAW, owner={"login": "other"})], []):
            with self.subTest(rows=rows), patch("steward.pages", return_value=rows):
                with self.assertRaises(s.Incomplete):
                    s.inventory()

    @patch("steward.fetch", return_value='{"public_repos": 1}')
    @patch("steward.pages", return_value=[RAW])
    def test_expected_inventory(self, *_):
        self.assertEqual(s.inventory(), {"8": META})

    def test_only_permitted_hosts(self):
        for url in ("http://shieldedlabs.net/", "https://shieldedlabs.net.invalid/a",
                    "https://user@api.github.com/", "file:///etc/hosts"):
            with self.assertRaises(s.Incomplete):
                s.fetch(url)
        self.assertTrue(s.allowed("https://shieldedlabs.net/fees/"))

    def test_partial_inventory_never_written(self):
        with tempfile.TemporaryDirectory() as out, patch("sys.argv", ["run", "--output", out]), \
                patch("steward.inventory", side_effect=s.Incomplete):
            with self.assertRaises(s.Incomplete):
                s.main()
            self.assertFalse(list(Path(out).iterdir()))

    def test_same_week_is_a_noop(self):
        with tempfile.TemporaryDirectory() as out, patch("steward.inventory") as inventory:
            previous = Path(out, "old.json")
            previous.write_text(json.dumps({"date": str(s.datetime.now(s.ZONE).date())}))
            with patch("sys.argv", ["run", "--output", out, "--previous", str(previous)]):
                s.main()
            inventory.assert_not_called()
            self.assertFalse(Path(out, "state.json").exists())


class TriageTests(unittest.TestCase):
    def test_site_failures_need_confirmation_and_recovery(self):
        hit = {"site:one": (1, "check")}
        first, signals = s.select({}, hit, set())
        self.assertEqual(first, [])
        _, signals = s.select({"signals": signals}, {}, {"site:one"})
        second, signals = s.select({"signals": signals}, hit, set())
        self.assertEqual(second, ["check"])
        again, signals = s.select({"signals": signals}, hit, set())
        self.assertEqual(again, [])
        self.assertEqual(s.select({"signals": signals}, {}, set()), ([], {}))

    def test_top_three_and_backlog(self):
        hits = {str(n): (n, str(n)) for n in range(5)}
        picks, signals = s.select({}, hits, set())
        self.assertEqual(picks, ["0", "1", "2"])
        self.assertEqual(s.select({"signals": signals}, hits, set())[0], ["3", "4"])

    @patch("steward.pages", return_value=[])
    @patch("steward.fetch", return_value=True)
    def test_profile_and_archives(self, get, pages):
        repos = {"1": META, "2": dict(META, name="old", archived=True)}
        self.assertFalse(s.check(repos, TODAY, PROFILE)[0])
        self.assertEqual(get.call_count, 2)
        profile = PROFILE + " [Old](https://github.com/ShieldedLabs/old)"
        self.assertEqual(list(s.check(repos, TODAY, profile)[0]), ["archive:old"])
        self.assertEqual(pages.call_count, 2)

    @patch("steward.fetch", side_effect=s.Incomplete)
    @patch("steward.pages", return_value=[])
    def test_transient_site_error_does_not_mean_broken(self, *_):
        hits, unknown, stats = s.check({"1": META}, TODAY, PROFILE)
        self.assertFalse(hits)
        self.assertEqual(len(unknown), 2)
        self.assertEqual(stats[-1], 2)

    @patch("steward.fetch", return_value=True)
    def test_only_overdue_milestones_with_open_work(self, _):
        old = {"number": 1, "open_issues": 1, "due_on": "2026-12-08T00:00:00Z"}
        rows = [old, dict(old, number=2, open_issues=0), dict(old, number=3, due_on=None),
                dict(old, number=4, due_on="2026-12-14T00:00:00Z")]
        with patch("steward.pages", return_value=rows):
            hits, _, _ = s.check({"8": META}, TODAY, PROFILE)
        self.assertEqual(list(hits), ["due:8:1:2026-12-08"])

    def test_no_raw_fields_or_departed_names_in_new_report(self):
        old = {"date": "2026-12-08", "repos": {"1": {"name": "gone-repo"}}}
        doc, state = s.render(TODAY, {"2": dict(META, homepage="example.invalid")},
                              old, {}, set(), (0, 0, 0, 0), [])
        self.assertIn("1 joined and 1 left", doc)
        for value in ("gone-repo", "example.invalid"):
            self.assertNotIn(value, doc + json.dumps(state))
