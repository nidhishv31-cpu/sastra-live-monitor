"""Private stdio bridge between Electron and the local SASTRA monitor."""

import argparse
import json
import logging
import sys
import threading
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Queue

from sastra_schedule import ScanSchedule, SiteInterval
from sastrascan import (
    INTERVAL, LINK_VIEWS, PAGE_SIZE, SITES, apply_scan_schedule, codex_connection, open_store,
    register_windows_notifications, run_scan_round, write_csv,
)

LOG = logging.getLogger(__name__)


class DesktopMonitor:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.monitoring = False
        self.interval_deadline = 0
        self.scan_thread = None
        self.scan_started = None
        self.scan_sites = ()
        self.scan_errors = {}
        self.clock = threading.Thread(target=self.schedule_loop, name="desktop-schedule", daemon=True)
        self.clock.start()

    def state(self):
        with self.lock:
            schedule = self.store.schedule()
            remaining = max(0, self.interval_deadline - time.monotonic())
            return {
                "sites": [dict(row, url=SITES[site]) for site, row in self.store.states().items()],
                "schedule": asdict(schedule),
                "appearance": self.store.appearance(),
                "monitoring": self.monitoring and not schedule.enabled,
                "interval": INTERVAL,
                "intervalRemaining": remaining,
                "scanStarted": self.scan_started,
                "scanSites": self.scan_sites,
                "scanErrors": self.scan_errors,
                "revision": self.store.sample_revision(),
            }

    def start_scan(self, *, scheduled=False):
        with self.lock:
            if self.scan_started or self.stopping.is_set():
                return False
            claim = self.store.claim_scan(scheduled=scheduled)
            if not claim:
                return False
            self.scan_started = datetime.now(timezone.utc).isoformat()
            self.scan_sites = claim.sites
            self.scan_errors = {site: error for site, error in self.scan_errors.items()
                                if site not in claim.sites}
            if self.monitoring:
                self.interval_deadline = time.monotonic() + INTERVAL
            self.scan_thread = threading.Thread(target=self.run_scan, args=(claim,), name="desktop-scan")
            self.scan_thread.start()
            return True

    def scan_now(self):
        if not self.start_scan():
            raise ValueError("A scan is already running or finishing.")

    def run_scan(self, claim):
        events = Queue()
        try:
            run_scan_round(self.store, claim, events)
        except Exception:
            LOG.exception("Desktop scan could not finish")
        finally:
            errors = {}
            while not events.empty():
                site, _, error = events.get_nowait()
                if error:
                    errors[site] = error
            with self.lock:
                self.scan_errors = {**self.scan_errors, **errors}
                self.scan_started = None
                self.scan_sites = ()

    def set_monitoring(self, enabled):
        with self.lock:
            if enabled and self.store.schedule().enabled:
                raise ValueError("Disable the saved schedule to start 120-second monitoring.")
            self.monitoring = enabled
            if enabled:
                self.interval_deadline = time.monotonic()
                self.start_scan()

    def schedule_loop(self):
        while not self.stopping.wait(1):
            try:
                with self.lock:
                    if self.scan_started:
                        continue
                    schedule = self.store.schedule()
                    if schedule.enabled:
                        self.monitoring = False
                        if schedule.due(datetime.now(timezone.utc)):
                            self.start_scan(scheduled=True)
                    elif self.monitoring and time.monotonic() >= self.interval_deadline:
                        self.start_scan()
            except Exception:
                LOG.exception("Could not advance the desktop scan clock")

    def timeline(self):
        now = datetime.now(timezone.utc)
        start = now - timedelta(hours=24)
        return {"from": start.isoformat(), "until": now.isoformat(),
                "samples": [dict(row) for row in self.store.samples(start.isoformat())]}

    def link_filters(self, view, site=None, search="", days=None, checked_at=None):
        if view not in LINK_VIEWS or (site is not None and site not in SITES):
            raise ValueError("Choose a valid link view and website.")
        if days not in (None, 1, 7, 30):
            raise ValueError("Choose a supported history period.")
        if not isinstance(search, str) or len(search) > 500:
            raise ValueError("Search is limited to 500 characters.")
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat() if days else None
        return (view, site, search.strip(), since), checked_at

    def history(self, page=0, **filters):
        if type(page) is not int or not 0 <= page <= 1_000_000:
            raise ValueError("Choose a valid history page.")
        args, checked_at = self.link_filters(**filters)
        rows, count = self.store.history(*args, page=page, checked_at=checked_at)
        return {"links": [dict(row) for row in rows], "total": count, "size": PAGE_SIZE}

    def export_csv(self, path, **filters):
        args, checked_at = self.link_filters(**filters)
        rows = self.store.history(*args, page=None, checked_at=checked_at)
        write_csv(path, rows)
        return len(rows)

    def schedule_settings(self, enabled, expression, time_zone, background,
                          interval_value=None, interval_unit="minutes",
                          by_website=False, site_intervals=()):
        return ScanSchedule(bool(enabled), " ".join(expression.split()), time_zone.strip(), bool(background),
                            interval_value=interval_value, interval_unit=interval_unit, by_website=bool(by_website),
                            site_intervals=tuple(SiteInterval(**entry) for entry in site_intervals))

    def preview_schedule(self, **settings):
        schedule = self.schedule_settings(**settings)
        return self.store.plan_schedule(schedule, self.store.schedule(), datetime.now(timezone.utc)).next_run_at

    def save_schedule(self, **settings):
        schedule, warning = apply_scan_schedule(self.store, self.schedule_settings(**settings))
        with self.lock:
            if schedule.enabled:
                self.monitoring = False
        return {"schedule": asdict(schedule), "warning": warning}

    def appearance(self, value):
        if value not in ("Light", "Dark"):
            raise ValueError("Choose Light or Dark.")
        self.store.save_appearance(value)

    def codex(self):
        return codex_connection(self.store.path.parent)

    def serve(self):
        handlers = {
            "state": self.state, "timeline": self.timeline, "history": self.history,
            "exportCsv": self.export_csv, "scanNow": self.scan_now, "setMonitoring": self.set_monitoring,
            "previewSchedule": self.preview_schedule, "saveSchedule": self.save_schedule,
            "appearance": self.appearance, "codex": self.codex,
        }
        for line in sys.stdin:
            request_id = None
            try:
                request = json.loads(line)
                request_id = request["id"]
                handler = handlers.get(request["method"])
                if not handler:
                    raise ValueError("Unknown monitor command.")
                result = handler(**request.get("args", {}))
                response = {"id": request_id, "result": result}
            except Exception as exc:
                LOG.exception("Desktop command failed")
                response = {"id": request_id, "error": str(exc)}
            print(json.dumps(response), flush=True)

    def close(self):
        self.stopping.set()
        self.clock.join()
        if self.scan_thread:
            self.scan_thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    store = open_store(args.data_dir)
    try:
        register_windows_notifications()
    except OSError:
        LOG.exception("Could not register Windows notifications")
    monitor = DesktopMonitor(store)
    try:
        monitor.serve()
    finally:
        monitor.close()
