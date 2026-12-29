import csv
import json
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from requests.exceptions import ConnectionError, SSLError, Timeout

from sastra_desktop import DesktopMonitor
from sastrascan import (
    INTERVAL, MAX_PAGE_BYTES, SCAN_CONTROL, SITES, SURFACE, TEXT,
    MonitorApp, MonitorStore, ScanResult, ScheduleDialog, run_scheduled_check, scan_site, write_csv,
)
from sastra_schedule import ScanSchedule, SiteInterval


STAMP = "2026-01-02T03:04:05+00:00"
URL = SITES["Homepage"]
NOTICE = ("Straße % update", URL + "news")
RESULTS = ("Results", URL + "results")


def online(site, *links):
    return ScanResult(site, STAMP, "Online", "", 200, 125, frozenset(links))


class ScannerTests(unittest.TestCase):
    def setUp(self):
        session_patch = patch("sastrascan.requests.Session")
        self.Session = session_patch.start()
        self.addCleanup(session_patch.stop)
        self.session = self.Session.return_value.__enter__.return_value

    def response(self, body=b"", code=200, url=URL, headers=None, redirect=False):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = code
        response.is_redirect = redirect
        response.url = url
        response.headers = headers or {"Content-Type": "text/html"}
        response.encoding = "utf-8"
        response.iter_content.return_value = [body]
        return response

    def test_anonymous_verified_check_and_link_extraction(self):
        self.session.get.return_value = self.response(b"""
            <a href="/news#section">News</a><a href="/news">News</a>
            <a href="https://example.net/file"></a><a href="#top">Top</a>
            <a href="/captcha">Image</a><a href="/verification">CAPTCHA</a>
            <a href="javascript:alert(1)">Click</a><a href="mailto:a@example.net">Mail</a>
        """)
        scan = scan_site("Homepage", URL)
        self.assertEqual(scan.status, "Online")
        self.assertEqual(scan.links, {("News", URL + "news"), ("", "https://example.net/file")})
        self.assertGreaterEqual(scan.response_ms, 0)
        self.assertFalse(self.session.trust_env)
        self.session.get.assert_called_once()
        self.assertIs(self.session.get.call_args.kwargs["verify"], True)

    def test_redirect_resolution_and_scope(self):
        target = "https://sas.sastra.edu/news/"
        redirect = self.response(code=302, headers={"Location": target}, redirect=True)
        self.session.get.side_effect = [redirect, self.response(b'<a href="today">Today</a>', url=target)]
        self.assertEqual(scan_site("Homepage", URL).links, {("Today", target + "today")})
        self.session.get.reset_mock()
        for url in ("http://sas.sastra.edu/news", "https://sastra.edu.example.net/", "https://user@sastra.edu/"):
            with self.subTest(url=url):
                self.session.get.side_effect = [self.response(
                    code=302, headers={"Location": url}, redirect=True,
                )]
                self.assertEqual(scan_site("Homepage", URL).status, "Redirect blocked")
        self.assertEqual(self.session.get.call_count, 3)

    def test_failure_states_have_no_baseline_data(self):
        for error, status in ((SSLError(), "SSL error"), (Timeout(), "Timed out"),
                              (ConnectionError(), "Connection error")):
            with self.subTest(status=status):
                self.session.get.side_effect = error
                result = scan_site("Homepage", URL)
                self.assertEqual(result.status, status)
                self.assertIsNone(result.links)
        self.session.get.side_effect = None
        for response, status in (
            (self.response(code=403), "HTTP error"),
            (self.response(headers={"Content-Type": "application/json"}), "Unexpected content"),
            (self.response(b"x" * (MAX_PAGE_BYTES + 1)), "Page too large"),
        ):
            with self.subTest(status=status):
                self.session.get.return_value = response
                result = scan_site("Homepage", URL)
                self.assertEqual(result.status, status)
                self.assertIsNone(result.links)


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.store = MonitorStore(self.path / "monitor.sqlite3")

    def test_persistent_baseline_removals_and_outage_deduplication(self):
        self.assertIsNone(self.store.record(online("Homepage", NOTICE)))
        failure = ScanResult("Homepage", STAMP, "SSL error", "Invalid certificate")
        self.assertEqual(self.store.record(failure), ("check failed", "Invalid certificate"))
        reopened = MonitorStore(self.store.path)
        self.assertEqual(reopened.states()["Homepage"]["link_count"], 1)
        self.assertIsNone(reopened.record(replace(failure, status="Connection error")))
        self.assertEqual(reopened.history("Removed", None, "", None, page=None), [])
        recovered = reopened.record(online("Homepage", RESULTS))
        self.assertEqual(recovered, ("links changed", "Website is accessible again. Added 1. Removed 1."))
        self.assertEqual(reopened.record(failure), ("check failed", "Invalid certificate"))
        self.assertEqual(reopened.record(online("Homepage", RESULTS))[0], "recovered")
        self.assertIsNone(reopened.record(online("Homepage", RESULTS)))
        for kind, link in (("Added", RESULTS), ("Removed", NOTICE)):
            rows, count = reopened.history(kind, "Homepage", "", None)
            self.assertEqual(count, 1)
            self.assertEqual((rows[0]["label"], rows[0]["url"]), link)

    def test_legacy_import_keeps_empty_and_named_baselines(self):
        (self.path / "PWI_links.json").write_text("[]", encoding="utf-8")
        (self.path / "Homepage_links.json").write_text(
            json.dumps([f"{NOTICE[0]} | {NOTICE[1]}", RESULTS[1]]), encoding="utf-8",
        )
        self.store.import_legacy((self.path,))
        self.assertEqual(self.store.states()["PWI"]["link_count"], 0)
        self.assertIsNone(self.store.record(online("Homepage", NOTICE, ("", RESULTS[1]))))
        self.assertEqual(self.store.record(online("PWI", RESULTS)), ("links changed", "Added 1. Removed 0."))
        self.store.import_legacy((self.path,))
        self.assertIsNone(self.store.record(online("PWI", RESULTS)))

    def test_filters_pagination_and_csv(self):
        for site in ("Homepage", "PWI"):
            self.store.record(online(site))
        links = tuple((f"Link {n}", f"{URL}page/{n}") for n in range(102))
        formula = ("=1+1", URL + "formula")
        self.store.record(online("Homepage", NOTICE, formula, *links))
        self.store.record(online("PWI", NOTICE))
        self.assertEqual(self.store.history("Added", "Homepage", "STRASSE %", None)[1], 1)
        self.assertEqual(self.store.history("Added", None, "/formula", None)[1], 1)
        self.assertEqual(self.store.history("Added", "PWI", "", None)[1], 1)
        self.assertEqual(self.store.history("Added", None, "", "2026-02-01")[1], 0)
        page, count = self.store.history("Added", "Homepage", "", None, page=1)
        self.assertEqual((len(page), count), (4, 104))
        rows = self.store.history("Added", "Homepage", "", None, page=None)
        path = self.path / "history.csv"
        write_csv(path, rows)
        with path.open(encoding="utf-8-sig", newline="") as file:
            exported = list(csv.reader(file))
        self.assertEqual(len(exported), 105)
        self.assertIn([STAMP, "Homepage", "Added", "'=1+1", formula[1]], exported)

    def test_snapshot_separates_found_unchanged_and_removed_across_an_outage(self):
        stable = ("Still there", URL + "stable")
        self.store.record(online("Homepage", NOTICE, stable))
        self.assertEqual(self.store.history("Found", "Homepage", "", None)[1], 2)
        self.assertEqual(self.store.history("Unchanged", "Homepage", "", None)[1], 0)
        second = "2026-01-03T03:04:05+00:00"
        self.store.record(replace(online("Homepage", RESULTS, stable), checked_at=second))
        self.store.record(ScanResult("Homepage", "2026-01-04T03:04:05+00:00",
                                     "SSL error", "Invalid certificate"))
        reopened = MonitorStore(self.store.path)
        for kind, expected in (("Found", {RESULTS[1], stable[1]}), ("Unchanged", {stable[1]}),
                               ("Added", {RESULTS[1]}), ("Removed", {NOTICE[1]})):
            rows, count = reopened.history(kind, "Homepage", "", second)
            self.assertEqual(count, len(expected))
            self.assertEqual({row["url"] for row in rows}, expected)
            self.assertEqual({row["checked_at"] for row in rows}, {second})
        path = self.path / "unchanged.csv"
        write_csv(path, reopened.history("Unchanged", "Homepage", "", second, page=None))
        self.assertIn(f"Homepage,Unchanged,{stable[0]},{stable[1]}", path.read_text(encoding="utf-8-sig"))

    def test_existing_database_keeps_baselines_and_history_after_upgrade(self):
        path = self.path / "previous.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE site_state (
                    site TEXT PRIMARY KEY, has_baseline INTEGER NOT NULL DEFAULT 0,
                    checked_at TEXT, status TEXT, detail TEXT,
                    http_code INTEGER, response_ms INTEGER, link_count INTEGER
                );
                CREATE TABLE baseline_links (
                    site TEXT NOT NULL REFERENCES site_state(site), label TEXT NOT NULL,
                    url TEXT NOT NULL, PRIMARY KEY (site, label, url)
                );
                CREATE TABLE link_changes (
                    id INTEGER PRIMARY KEY, site TEXT NOT NULL REFERENCES site_state(site),
                    kind TEXT NOT NULL, checked_at TEXT NOT NULL, label TEXT NOT NULL, url TEXT NOT NULL
                );
                CREATE TABLE scan_schedule (
                    id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, expression TEXT NOT NULL,
                    time_zone TEXT NOT NULL, background INTEGER NOT NULL, next_run_at TEXT, last_run_at TEXT
                );
            """)
            db.execute("INSERT INTO site_state VALUES ('Homepage', 1, ?, 'Online', '', 200, 125, 1)",
                       (STAMP,))
            db.execute("INSERT INTO baseline_links VALUES ('Homepage', ?, ?)", NOTICE)
            db.execute("INSERT INTO link_changes VALUES (1, 'Homepage', 'Removed', ?, ?, ?)",
                       (STAMP, *RESULTS))
            db.execute("INSERT INTO scan_schedule VALUES (1, 1, '0 9 * * 1-5', 'UTC', 0, ?, NULL)", (STAMP,))
        upgraded = MonitorStore(path)
        self.assertEqual(upgraded.schedule(), ScanSchedule(
            enabled=True, expression='0 9 * * 1-5', time_zone='UTC', next_run_at=STAMP,
        ))
        rows, count = upgraded.history("Found", "Homepage", "", None)
        self.assertEqual((count, rows[0]["checked_at"], rows[0]["url"]), (1, STAMP, NOTICE[1]))
        self.assertEqual(upgraded.history("Removed", "Homepage", "", None)[1], 1)
        self.assertEqual(upgraded.history("Unchanged", "Homepage", "", None)[1], 0)
        self.assertIsNone(upgraded.record(online("Homepage", NOTICE)))
        self.assertEqual(upgraded.history("Unchanged", "Homepage", "", None)[1], 1)

    def test_schedule_validates_cron_and_matches_the_chosen_time_zone(self):
        friday = datetime(2026, 12, 25, 6, tzinfo=timezone.utc)
        schedule = ScanSchedule(enabled=True)
        saved = self.store.save_schedule(schedule, now=friday)
        self.assertEqual(saved.next_run_at, "2026-12-28T03:30:00+00:00")
        self.assertEqual(MonitorStore(self.store.path).schedule(), saved)
        for invalid in (replace(schedule, expression="30 9"),
                        replace(schedule, expression="0 9 31 2 *"),
                        replace(schedule, time_zone="Not/AZone")):
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                self.store.save_schedule(invalid, now=friday)
        self.assertEqual(self.store.schedule(), saved)

    def test_numbered_interval_keeps_its_cadence_after_a_missed_run(self):
        now = datetime(2026, 12, 25, 0, 58, tzinfo=timezone.utc)
        schedule = ScanSchedule(enabled=True, background=True, interval_value=7, interval_unit="minutes")
        saved = self.store.save_schedule(schedule, now=now)
        self.assertEqual(saved.next_run_at, "2026-12-25T01:05:00+00:00")
        other = MonitorStore(self.store.path)
        late = now + timedelta(minutes=15)
        self.assertEqual(other.schedule(), saved)
        token = other.claim_scan(scheduled=True, background=True, now=late)
        self.assertIsNotNone(token)
        other.release_scan(token)
        advanced = self.store.schedule()
        self.assertEqual(advanced.last_run_at, late.isoformat())
        self.assertEqual(advanced.next_run_at, "2026-12-25T01:19:00+00:00")
        self.assertIsNone(self.store.claim_scan(scheduled=True, now=late))
        redisplayed = self.store.save_schedule(replace(schedule, time_zone="UTC"), now=late)
        self.assertEqual(redisplayed.next_run_at, advanced.next_run_at)
        changed = self.store.save_schedule(replace(redisplayed, interval_value=2, interval_unit="hours"), now=late)
        self.assertEqual(changed.next_run_at, "2026-12-25T03:13:00+00:00")

    def test_intervals_support_elapsed_hours_and_days_and_validate_whole_numbers(self):
        now = datetime(2026, 3, 7, 16, tzinfo=timezone.utc)
        schedule = ScanSchedule(enabled=True, interval_value=2, interval_unit="days", time_zone="America/New_York")
        self.assertEqual(schedule.next_after(now), "2026-03-09T16:00:00+00:00")
        for invalid in (replace(schedule, interval_value=0), replace(schedule, interval_value=1.5),
                        replace(schedule, interval_value=True), replace(schedule, interval_unit="seconds"),
                        replace(schedule, interval_value=9999999999999)):
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                self.store.save_schedule(invalid, now=now)

    def test_per_website_intervals_only_claim_due_sites_and_keep_independent_cadences(self):
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        settings = ScanSchedule(
            enabled=True, by_website=True, background=True,
            site_intervals=(SiteInterval("PWI", False, 2), SiteInterval("Homepage", True, 5),
                            SiteInterval("Exam Results", True, 2)),
        )
        self.store.save_schedule(settings, now=now)
        reopened = MonitorStore(self.store.path)
        self.assertEqual(reopened.schedule().next_run_at, "2026-12-25T00:02:00+00:00")
        self.assertIsNone(reopened.claim_scan(scheduled=True, now=now + timedelta(minutes=1)))
        for minute, expected in ((2, ("Exam Results",)), (4, ("Exam Results",)),
                                 (5, ("Homepage",)), (10, ("Homepage", "Exam Results"))):
            with self.subTest(minute=minute):
                current = now + timedelta(minutes=minute)
                claim = reopened.claim_scan(scheduled=True, background=True, now=current)
                self.assertIsNotNone(claim)
                self.assertEqual(claim.sites, expected)
                self.assertIsNone(self.store.claim_scan(scheduled=True, now=current))
                reopened.release_scan(claim)
        saved = self.store.schedule()
        by_site = {entry.site: entry for entry in saved.site_intervals}
        self.assertIsNone(by_site["PWI"].next_run_at)
        self.assertEqual(by_site["Homepage"].next_run_at, "2026-12-25T00:15:00+00:00")
        self.assertEqual(by_site["Exam Results"].next_run_at, "2026-12-25T00:12:00+00:00")
        manual = self.store.claim_scan(now=now + timedelta(minutes=11))
        self.assertEqual(manual.sites, tuple(SITES))
        self.store.release_scan(manual)
        self.assertEqual(self.store.schedule(), saved)
        updated = replace(saved, site_intervals=tuple(
            replace(entry, interval_value=7) if entry.site == "Homepage" else entry
            for entry in saved.site_intervals
        ))
        changed = self.store.save_schedule(updated, now=now + timedelta(minutes=11))
        by_site = {entry.site: entry for entry in changed.site_intervals}
        self.assertEqual(by_site["Homepage"].next_run_at, "2026-12-25T00:18:00+00:00")
        self.assertEqual(by_site["Exam Results"].next_run_at, "2026-12-25T00:12:00+00:00")

    def test_background_worker_scans_only_the_due_website(self):
        now = datetime.now(timezone.utc)
        self.store.save_schedule(
            ScanSchedule(enabled=True, by_website=True, background=True,
                         site_intervals=(SiteInterval("PWI", False, 2), SiteInterval("Homepage", True, 5),
                                         SiteInterval("Exam Results", True, 2))),
            now=now - timedelta(minutes=3),
        )
        with patch("sastrascan.scan_site", return_value=online("Exam Results", RESULTS)) as scan:
            self.assertTrue(run_scheduled_check(self.store))
            scan.assert_called_once_with("Exam Results", SITES["Exam Results"])
        self.assertIsNone(self.store.states()["Homepage"]["checked_at"])
        self.assertEqual(self.store.states()["Exam Results"]["status"], "Online")

    def test_desktop_worker_reports_only_due_websites_as_scanning(self):
        now = datetime.now(timezone.utc)
        self.store.save_schedule(
            ScanSchedule(enabled=True, by_website=True,
                         site_intervals=(SiteInterval("PWI", False, 2), SiteInterval("Homepage", True, 5),
                                         SiteInterval("Exam Results", True, 2))),
            now=now - timedelta(minutes=3),
        )
        monitor = DesktopMonitor(self.store)
        completed = threading.Event()

        def check(site, _url):
            completed.wait(5)
            return online(site, RESULTS)

        try:
            with patch("sastrascan.scan_site", side_effect=check) as scan:
                try:
                    self.assertTrue(monitor.start_scan(scheduled=True))
                    self.assertEqual(monitor.state()["scanSites"], ("Exam Results",))
                finally:
                    completed.set()
                    if monitor.scan_thread:
                        monitor.scan_thread.join(5)
                scan.assert_called_once_with("Exam Results", SITES["Exam Results"])
            self.assertEqual(monitor.state()["scanSites"], ())
        finally:
            monitor.close()
    def test_timeline_samples_keep_scan_metrics_and_link_counts(self):
        later = "2026-01-02T03:06:05+00:00"
        failed = "2026-01-02T03:08:05+00:00"
        self.store.record(online("Homepage", NOTICE))
        self.store.record(replace(online("Homepage", RESULTS), checked_at=later, response_ms=320))
        self.store.record(ScanResult("Homepage", failed, "SSL error", "Invalid certificate"))
        reopened = MonitorStore(self.store.path)
        samples = reopened.samples(STAMP)
        self.assertEqual(reopened.sample_revision(), samples[-1]["id"])
        self.assertEqual([(row["status"], row["response_ms"], row["added"], row["removed"])
                          for row in samples], [("Online", 125, 0, 0), ("Online", 320, 1, 1),
                                               ("SSL error", None, 0, 0)])
        rows, count = reopened.history("Removed", "Homepage", "", None, checked_at=later)
        self.assertEqual((count, rows[0]["url"]), (1, NOTICE[1]))
        self.assertEqual(reopened.history("Removed", "Homepage", "", None, checked_at=failed)[1], 0)

    def test_electron_bridge_records_a_manual_round_in_the_shared_database(self):
        monitor = DesktopMonitor(self.store)
        try:
            def check(site, _url):
                return replace(online(site, NOTICE), checked_at=datetime.now(timezone.utc).isoformat())

            with patch("sastrascan.scan_site", side_effect=check) as scan:
                monitor.scan_now()
                monitor.scan_thread.join(5)
                self.assertFalse(monitor.scan_thread.is_alive())
            self.assertEqual(scan.call_count, len(SITES))
            status = monitor.state()
            self.assertIsNone(status["scanStarted"])
            self.assertTrue(all(site["status"] == "Online" for site in status["sites"]))
            self.assertEqual(len(monitor.timeline()["samples"]), len(SITES))
            self.assertEqual(monitor.history(view="Found", site="Homepage")["total"], 1)
            csv_path = self.path / "export.csv"
            self.assertEqual(monitor.export_csv(csv_path, view="Found", site="Homepage"), 1)
            self.assertIn(NOTICE[1], csv_path.read_text(encoding="utf-8-sig"))
        finally:
            monitor.close()

    def test_dashboard_and_background_processes_share_one_due_scan(self):
        now = datetime.now(timezone.utc)
        schedule = ScanSchedule(enabled=True, expression="* * * * *")
        self.store.save_schedule(schedule, now=now - timedelta(minutes=3))
        self.assertFalse(run_scheduled_check(self.store))
        self.store.save_schedule(replace(schedule, background=True), now=now)
        other = MonitorStore(self.store.path)
        token = other.claim_scan(now=now)
        self.assertIsNotNone(token)
        self.assertFalse(run_scheduled_check(self.store))
        self.assertIsNone(other.schedule().last_run_at)
        self.store.release_scan(token)
        with patch("sastrascan.scan_site", side_effect=lambda site, _url: online(site, NOTICE)) as scan:
            self.assertTrue(run_scheduled_check(self.store))
            self.assertFalse(run_scheduled_check(other))
            self.assertEqual(scan.call_count, len(SITES))
        self.assertIsNotNone(other.schedule().last_run_at)
        self.assertTrue(all(row["status"] == "Online" for row in other.states().values()))
        token = other.claim_scan()
        self.assertIsNotNone(token)
        other.release_scan(token)


class DashboardTests(unittest.TestCase):
    def test_dashboard_controls_remain_responsive_during_scans(self):
        with TemporaryDirectory(dir=".") as temp:
            store = MonitorStore(Path(temp) / "db.sqlite3")
            store.record(online("Homepage", NOTICE))
            gate = threading.Event()
            worker_ids = set()

            def fake_check(site, _url):
                worker_ids.add(threading.get_ident())
                if not gate.wait(5):
                    raise TimeoutError("Test did not release scanner")
                return online(site, RESULTS)

            app = MonitorApp(store)
            app.update()
            try:
                with patch("sastrascan.scan_site", side_effect=fake_check) as scan, patch("sastrascan.notify"):
                    self.assertEqual(app.timer_value.cget("text"), "Paused")
                    app.site_rows["Homepage"].links.invoke()
                    self.assertEqual(app.site_filter.get(), "Homepage")
                    self.assertEqual(app.kind, "Found")
                    self.assertEqual({row["url"] for row in app.history_rows.values()}, {NOTICE[1]})
                    self.check_theme_switch(app, store)
                    app.scan_button.invoke()
                    app.update()
                    self.assertEqual(app.pending, set(SITES))
                    self.assertEqual(app.scan_button.cget("state"), "disabled")
                    self.assertEqual(app.timer_value.cget("text"), "0 of 3")
                    self.assertFalse(app.monitoring)
                    gate.set()
                    self.finish_round(app)
                    self.assertEqual(scan.call_count, 3)
                    self.assertNotIn(threading.get_ident(), worker_ids)
                    self.assertEqual(app.timer_value.cget("text"), "Paused")
                    app.toggle_button.invoke()
                    self.assertTrue(app.monitoring)
                    self.assertLessEqual(app.next_scan - time.monotonic(), INTERVAL)
                    self.finish_round(app)
                    self.assertEqual(app.timer_label.cget("text"), "Next check")
                    app.next_scan = time.monotonic() - 1
                    self.wait_for(app, lambda: scan.call_count == 9)
                    self.finish_round(app)
                    app.toggle_button.invoke()
                    self.assertFalse(app.monitoring)
                    app.tabs["Unchanged"].invoke()
                    self.assertEqual({row["url"] for row in app.history_rows.values()}, {RESULTS[1]})
                    app.tabs["Removed"].invoke()
                    item, = app.tree.get_children()
                    app.tree.selection_set(item)
                    app.select_link()
                    self.assertEqual(app.address.get(), NOTICE[1])
                    with patch("sastrascan.webbrowser.open", return_value=True) as open_url:
                        app.open_button.invoke()
                        open_url.assert_called_once_with(NOTICE[1])
                    path = Path(temp) / "filtered.csv"
                    with patch("sastrascan.filedialog.asksaveasfilename", return_value=path), \
                         patch("sastrascan.messagebox.showinfo") as exported:
                        app.export_button.invoke()
                        self.wait_for(app, lambda: not app.exporting)
                        exported.assert_called_once()
                    self.assertIn(NOTICE[1], path.read_text(encoding="utf-8-sig"))
                    app.search.set("not present")
                    self.wait_for(app, lambda: not app.tree.get_children())
                    dialog = ScheduleDialog(app)
                    dialog.expression.set("invalid")
                    self.assertEqual(dialog.save_button.cget("state"), "disabled")
                    dialog.timing.set("Every")
                    dialog.interval.set("7")
                    dialog.enabled.set(True)
                    dialog.save_button.invoke()
                    self.wait_for(app, lambda: app.scan_schedule.enabled)
                    self.assertEqual(app.toggle_button.cget("state"), "disabled")
                    self.assertEqual(app.scan_button.cget("state"), "normal")
                    self.assertEqual(store.schedule().interval_value, 7)
                    self.assertEqual(store.schedule().interval_unit, "minutes")
            finally:
                gate.set()
                app.close()
                app.mainloop()

    def check_theme_switch(self, app, store):
        item, = app.tree.get_children()
        app.tree.selection_set(item)
        app.select_link()
        self.assertEqual(app.theme_button.cget("text"), "Dark mode")
        app.theme_button.invoke()
        app.update()
        self.assertEqual(app.theme_button.cget("text"), "Light mode")
        self.assertEqual(app.style.lookup("Monitor.Treeview", "background"), SURFACE[1])
        self.assertEqual(app.style.lookup("Monitor.Treeview", "foreground"), TEXT[1])
        self.assertEqual(app.scan_button.cget("background"), SCAN_CONTROL[1])
        self.assertEqual(app.site_filter.get(), "Homepage")
        self.assertEqual(app.address.get(), NOTICE[1])
        self.assertEqual(MonitorStore(store.path).appearance(), "Dark")
        popup = app.tk.call("ttk::combobox::PopdownWindow", str(app.site_filter))
        self.assertEqual(app.tk.call(f"{popup}.f.l", "cget", "-background"), SURFACE[1])
        app.theme_button.invoke()
        self.assertEqual(app.theme_button.cget("text"), "Dark mode")
        self.assertEqual(app.style.lookup("Monitor.Treeview", "background"), SURFACE[0])
        self.assertEqual(store.appearance(), "Light")

    def finish_round(self, app):
        self.wait_for(app, lambda: not app.scan_active)

    def wait_for(self, app, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        self.assertTrue(condition())


if __name__ == "__main__":
    unittest.main()
