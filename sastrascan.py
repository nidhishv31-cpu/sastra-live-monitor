"""SASTRA Live Monitor, a desktop monitor for three public SASTRA pages."""

import csv
import json
import logging
import math
import os
import sqlite3
import sys
import threading
import time
import tkinter as tk
import webbrowser
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urldefrag, urljoin, urlsplit

import customtkinter as ctk
import requests
from bs4 import BeautifulSoup


APP_NAME = "SASTRA Live Monitor"
WINDOWS_APP_ID = "Sastra.LiveMonitor"
SITES = {
    "PWI": "https://webstream.sastra.edu/sastrapwi/",
    "Homepage": "https://www.sastra.edu/",
    "Exam Results": "https://sas.sastra.edu/examresult/",
}
LINK_VIEWS = ("Found", "Added", "Removed", "Unchanged")
INTERVAL = 120
TIMEOUT = 20
MAX_PAGE_BYTES = 8 * 1024 * 1024
PAGE_SIZE = 100
HEADERS = {"User-Agent": "SASTRA-Public-Website-Monitor/1.0"}
LEGACY_DIRS = (
    Path(__file__).resolve().parent / "monitor_data",
    Path(__file__).resolve().parent.parent / "hallplan" / "monitor_data",
)
LOG = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def display_time(stamp):
    return datetime.fromisoformat(stamp).astimezone().strftime("%d %b %Y, %H:%M:%S")


def web_url(url):
    """Return parsed HTTP(S) URLs with a hostname and no embedded credentials."""
    try:
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            return parts
    except ValueError:
        pass
    return None


def public_sastra_page(url):
    parts = web_url(url)
    if parts and parts.scheme == "https":
        return parts.hostname == "sastra.edu" or parts.hostname.endswith(".sastra.edu")
    return False


def extract_links(html, page_url, encoding=None):
    soup = BeautifulSoup(html, "html.parser", from_encoding=encoding)
    links = set()
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith("#"):
            continue
        label = anchor.get_text(" ", strip=True)
        try:
            url = urldefrag(urljoin(page_url, href))[0]
        except ValueError:
            continue
        if web_url(url) and "captcha" not in url.lower() and "captcha" not in label.lower():
            links.add((label, url))
    return frozenset(links)


@dataclass(frozen=True)
class ScanResult:
    site: str
    checked_at: str
    status: str
    detail: str
    http_code: int | None = None
    response_ms: int | None = None
    links: frozenset[tuple[str, str]] | None = None


def scan_site(site, url):
    started = time.monotonic()

    def result(status, detail, code=None, latency=None, links=None):
        return ScanResult(site, utc_now(), status, detail, code, latency, links)

    try:
        with requests.Session() as session:
            # Prevent Requests from loading credentials from the user's .netrc.
            session.trust_env = False
            for _ in range(6):
                if not public_sastra_page(url):
                    return result("Redirect blocked", "The target is outside SASTRA HTTPS.")
                session.cookies.clear()
                with session.get(
                    url, headers=HEADERS, timeout=TIMEOUT, verify=True,
                    allow_redirects=False, stream=True,
                ) as response:
                    code = response.status_code
                    latency = round((time.monotonic() - started) * 1000)
                    if response.is_redirect:
                        if latency >= TIMEOUT * 1000:
                            return result("Timed out", "The redirect chain took too long.", code, latency)
                        url = urljoin(response.url, response.headers["Location"])
                        continue
                    if code != 200:
                        return result("HTTP error", f"HTTP {code} from the website.", code, latency)
                    content_type = response.headers.get("Content-Type", "")
                    media_type = content_type.partition(";")[0].strip().lower()
                    if media_type and media_type not in ("text/html", "application/xhtml+xml"):
                        return result("Unexpected content", "The response was not HTML.", code, latency)
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        body.extend(chunk)
                        if len(body) > MAX_PAGE_BYTES:
                            return result("Page too large", "The page exceeds 8 MiB.", code, latency)
                        if time.monotonic() - started > TIMEOUT:
                            return result("Timed out", "The page body took too long.", code, latency)
                    encoding = response.encoding if "charset=" in content_type.lower() else None
                    links = extract_links(bytes(body), response.url, encoding)
                    return result("Online", "", code, latency, links)
            return result("Redirect blocked", "Too many redirects from the website.")
    except requests.exceptions.SSLError:
        return result("SSL error", "The HTTPS connection could not be verified.")
    except requests.exceptions.Timeout:
        return result("Timed out", "The website took too long to respond.")
    except requests.exceptions.ConnectionError:
        return result("Connection error", "Could not connect to or finish reading the website.")
    except (requests.exceptions.RequestException, ValueError) as exc:
        LOG.info("Request failed for %s: %s", site, exc)
        return result("Request error", "The website request could not be completed.")


class MonitorStore:
    def __init__(self, path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS site_state (
                    site TEXT PRIMARY KEY,
                    has_baseline INTEGER NOT NULL DEFAULT 0,
                    checked_at TEXT,
                    status TEXT,
                    detail TEXT,
                    http_code INTEGER,
                    response_ms INTEGER,
                    link_count INTEGER,
                    baseline_checked_at TEXT
                );
                CREATE TABLE IF NOT EXISTS baseline_links (
                    site TEXT NOT NULL REFERENCES site_state(site),
                    label TEXT NOT NULL,
                    url TEXT NOT NULL,
                    seen_before INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (site, label, url)
                );
                CREATE TABLE IF NOT EXISTS link_changes (
                    id INTEGER PRIMARY KEY,
                    site TEXT NOT NULL REFERENCES site_state(site),
                    kind TEXT NOT NULL CHECK (kind IN ('Added', 'Removed')),
                    checked_at TEXT NOT NULL,
                    label TEXT NOT NULL,
                    url TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS history_by_kind
                ON link_changes (kind, checked_at DESC, id DESC);
                CREATE INDEX IF NOT EXISTS history_by_site
                ON link_changes (site, kind, checked_at DESC, id DESC);
                CREATE TABLE IF NOT EXISTS preferences (
                    name TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            if "baseline_checked_at" not in {row["name"] for row in db.execute("PRAGMA table_info(site_state)")}:
                db.execute("ALTER TABLE site_state ADD COLUMN baseline_checked_at TEXT")
                db.execute("UPDATE site_state SET baseline_checked_at = checked_at WHERE status = 'Online'")
            if "seen_before" not in {row["name"] for row in db.execute("PRAGMA table_info(baseline_links)")}:
                db.execute("ALTER TABLE baseline_links ADD COLUMN seen_before INTEGER NOT NULL DEFAULT 0")
            db.executemany("INSERT OR IGNORE INTO site_state(site) VALUES (?)",
                           ((site,) for site in SITES))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.create_function("casefold", 1, str.casefold, deterministic=True)
        return db

    def appearance(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT value FROM preferences WHERE name = 'appearance'").fetchone()
            return "Dark" if row and row["value"] == "Dark" else "Light"

    def save_appearance(self, mode):
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO preferences VALUES ('appearance', ?)
                   ON CONFLICT(name) DO UPDATE SET value = excluded.value""",
                (mode,),
            )

    def import_legacy(self, directories):
        """Seed missing SQLite baselines from the original script's JSON files."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT site FROM site_state WHERE has_baseline = 0").fetchall():
                site = row["site"]
                for directory in directories:
                    path = directory / f"{site}_links.json"
                    try:
                        entries = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(entries, list) or not all(isinstance(x, str) for x in entries):
                            raise ValueError("Expected a list of links")
                        links = set()
                        for entry in entries:
                            label, separator, url = entry.rpartition(" | ")
                            if not separator:
                                url = entry
                            if not web_url(url):
                                raise ValueError("Invalid link in legacy baseline")
                            links.add((label, url))
                    except FileNotFoundError:
                        continue
                    except (OSError, ValueError):
                        LOG.warning("Could not import legacy baseline %s", path, exc_info=True)
                        continue
                    db.executemany("INSERT INTO baseline_links (site, label, url) VALUES (?, ?, ?)",
                                   ((site, label, url) for label, url in links))
                    db.execute("UPDATE site_state SET has_baseline = 1, link_count = ? WHERE site = ?",
                               (len(links), site))
                    break

    def states(self):
        with closing(self.connect()) as db:
            return {row["site"]: row for row in db.execute("SELECT * FROM site_state")}

    def record(self, scan):
        """Commit status, baseline and history together, then describe any toast."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM site_state WHERE site = ?", (scan.site,)).fetchone()
            added, removed = set(), set()
            if scan.links is not None:
                previous = {
                    (row["label"], row["url"])
                    for row in db.execute("SELECT label, url FROM baseline_links WHERE site = ?",
                                          (scan.site,))
                }
                added = scan.links - previous
                removed = previous - scan.links
                db.executemany("DELETE FROM baseline_links WHERE site = ? AND label = ? AND url = ?",
                               ((scan.site, label, url) for label, url in removed))
                db.execute("UPDATE baseline_links SET seen_before = 1 WHERE site = ? AND seen_before = 0",
                           (scan.site,))
                db.executemany("INSERT INTO baseline_links (site, label, url) VALUES (?, ?, ?)",
                               ((scan.site, label, url) for label, url in added))
                if old["has_baseline"]:
                    db.executemany(
                        """INSERT INTO link_changes (site, kind, checked_at, label, url)
                           VALUES (?, ?, ?, ?, ?)""",
                        ((scan.site, kind, scan.checked_at, label, url)
                         for kind, links in (("Added", added), ("Removed", removed))
                         for label, url in sorted(links)),
                    )
            db.execute(
                """UPDATE site_state SET checked_at = ?, status = ?, detail = ?, http_code = ?,
                   response_ms = ?, link_count = ?, has_baseline = ?, baseline_checked_at = ?
                   WHERE site = ?""",
                (scan.checked_at, scan.status, scan.detail, scan.http_code, scan.response_ms,
                 old["link_count"] if scan.links is None else len(scan.links),
                 old["has_baseline"] or scan.links is not None,
                 old["baseline_checked_at"] if scan.links is None else scan.checked_at, scan.site),
            )

        if scan.links is None:
            if old["status"] in (None, "Online"):
                return "check failed", scan.detail
            return None

        recovered = old["status"] not in (None, "Online")
        if old["has_baseline"] and (added or removed):
            detail = f"Added {len(added)}. Removed {len(removed)}."
            if recovered:
                detail = "Website is accessible again. " + detail
            return "links changed", detail
        if recovered:
            return "recovered", "Website is accessible again."
        return None

    def history(self, kind, site, search, since, page=0):
        params = [kind]
        if kind in ("Found", "Unchanged"):
            source = """(SELECT b.site, ? AS kind, s.baseline_checked_at AS checked_at,
                               b.label, b.url, b.seen_before
                        FROM baseline_links b JOIN site_state s ON s.site = b.site)"""
            order = "checked_at DESC, site, label, url"
            clauses = ["seen_before = 1"] if kind == "Unchanged" else []
        else:
            source = "link_changes"
            order = "checked_at DESC, id DESC"
            clauses = ["kind = ?"]
        if site:
            clauses.append("site = ?")
            params.append(site)
        if search:
            clauses.append("(instr(casefold(label), ?) > 0 OR instr(casefold(url), ?) > 0)")
            params.extend([search.casefold()] * 2)
        if since:
            clauses.append("checked_at >= ?")
            params.append(since)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        query = f"SELECT site, kind, checked_at, label, url FROM {source}{where} ORDER BY {order}"
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            if page is None:
                return db.execute(query, params).fetchall()
            count = db.execute(f"SELECT count(*) FROM {source}{where}", params).fetchone()[0]
            rows = db.execute(query + " LIMIT ? OFFSET ?",
                              (*params, PAGE_SIZE, page * PAGE_SIZE)).fetchall()
            return rows, count


def register_windows_notifications():
    if sys.platform != "win32":
        return
    import ctypes
    import winreg

    # Windows identifies this unpackaged app's notifications by its AppUserModelID.
    key = rf"Software\Classes\AppUserModelId\{WINDOWS_APP_ID}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as app:
        winreg.SetValueEx(app, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)


def notify(site, suffix, detail):
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification, audio

        toast = Notification(app_id=WINDOWS_APP_ID, title=f"{site} {suffix}", msg=detail,
                             launch=SITES[site])
        toast.set_audio(audio.Default, loop=False)
        toast.add_actions(label="Open website", launch=SITES[site])
        toast.show()
    except Exception:
        LOG.exception("Could not send a Windows notification for %s", site)


def run_site_check(store, events, site, url):
    try:
        scan = scan_site(site, url)
        notice = store.record(scan)
    except Exception:
        LOG.exception("Could not complete the check for %s", site)
        events.put((site, None, "Check could not be saved. See monitor.log."))
    else:
        if notice:
            notify(site, *notice)
        events.put((site, scan, None))


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        column = "Link status" if rows and rows[0]["kind"] in ("Found", "Unchanged") else "Change"
        writer.writerow(("Timestamp (UTC)", "Website", column, "Link text", "URL"))
        for row in rows:
            label = row["label"]
            # Keep website-supplied text from becoming a spreadsheet formula.
            if label.startswith(("\t", "\r", "\n")) or label.lstrip().startswith(("=", "+", "-", "@")):
                label = "'" + label
            writer.writerow((row["checked_at"], row["site"], row["kind"], label, row["url"]))


TEXT = ("#192E43", "#E4EDF2")
CANVAS = ("#EBF0F2", "#101E2B")
SURFACE = ("#FFFFFF", "#182B3B")
INSET = ("#EBF0F2", "#22394A")
TEAL = ("#006759", "#8FE0C8")
MUTED = ("#4C6274", "#AEC3CF")
LINE = ("#CBD9DE", "#466277")
PALE_TEAL = ("#D9F1EA", "#234D49")
TEAL_HOVER = ("#B7E6D8", "#2D5F58")
RED = ("#9A3A35", "#FFB3AE")
PALE_RED = ("#F6E5E1", "#53333B")
AMBER = ("#795620", "#F4CD83")
FOCUS = ("#268C9B", "#8FE0C8")
ROW_STRIPE = ("#F3F7F8", "#1C3243")
SELECTION = ("#C6E9E0", "#315961")
HEADER = ("#192E43", "#132634")
HEADER_CONTROL = ("#243F56", "#223D4E")
HEADER_HOVER = ("#36566F", "#2D4E61")
SCAN_CONTROL = ("#FFFFFF", "#2A4355")
HEADER_TEXT = "#F1F7FA"
HEADER_MUTED = "#B9CFD9"
HEADER_CAPTION = "#BBE8DC"
FONT = "Segoe UI"


def native_pixels(widget, size):
    return round(size * ctk.ScalingTracker.get_widget_scaling(widget))


def native_font(widget, size, style="normal"):
    return FONT, -native_pixels(widget, size), style


def native_color(colors):
    return colors[1] if ctk.get_appearance_mode() == "Dark" else colors[0]


def label(parent, text="", size=13, color=TEXT, bold=False, anchor="w", **kwargs):
    return ctk.CTkLabel(
        parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
        text_color=color, anchor=anchor, **kwargs,
    )


class DashboardButton(tk.Button):
    def __init__(self, parent, text, command, background=SURFACE, foreground=TEXT, hover=INSET, **kwargs):
        super().__init__(
            parent, text=text, command=command, font=native_font(parent, 13, "bold"),
            relief="flat", borderwidth=0, takefocus=True, highlightthickness=2,
            cursor="hand2", padx=native_pixels(parent, 10), pady=native_pixels(parent, 4), **kwargs,
        )
        self.set_colors(background, foreground, hover)
        self.bind("<Return>", lambda _event: self.invoke())
        self.winfo_toplevel().native_buttons.append(self)

    def set_colors(self, background, foreground, hover):
        self.colors = (background, foreground, hover)
        self.apply_colors()

    def apply_colors(self):
        background, foreground, hover = map(native_color, self.colors)
        self.configure(background=background, foreground=foreground, activebackground=hover,
                       activeforeground=foreground, disabledforeground=native_color(MUTED),
                       highlightbackground=background, highlightcolor=native_color(FOCUS))


class WebsiteRow:
    def __init__(self, parent, row, site, url, open_url, show_links):
        identity = ctk.CTkFrame(parent, fg_color="transparent")
        identity.grid(row=row, column=0, sticky="ew", padx=(16, 8), pady=5)
        label(identity, site, size=14, bold=True, width=92, height=22).grid(row=0, column=0, sticky="w")
        address = DashboardButton(identity, url, lambda: open_url(url), foreground=TEAL)
        address.configure(font=native_font(identity, 12, "underline"), padx=0, pady=0)
        address.grid(row=0, column=1, padx=(4, 0), sticky="w")
        self.status = label(parent, size=13, bold=True)
        self.response = label(parent)
        self.checked = label(parent, color=MUTED)
        self.links = DashboardButton(parent, "—", lambda: show_links(site), foreground=TEAL)
        self.links.configure(font=native_font(parent, 12, "underline"), padx=0, pady=0)
        for column, item in enumerate((self.status, self.response, self.checked, self.links), 1):
            item.grid(row=row, column=column, sticky="w", padx=(0, 10))
        ctk.CTkFrame(parent, height=1, fg_color=INSET, corner_radius=0).grid(
            row=row + 1, column=0, columnspan=5, sticky="ew", padx=16,
        )
        self.link_count = None

    def update(self, status, checked_at=None, http_code=None, response_ms=None, link_count=None):
        if link_count is not None:
            self.link_count = link_count
        color = TEAL if status == "Online" else RED
        if status in ("Waiting", "Checking…"):
            color = MUTED if status == "Waiting" else AMBER
        self.status.configure(text=status, text_color=color)
        response = "—" if response_ms is None else f"{response_ms:,} ms"
        if http_code is not None:
            response += f" / HTTP {http_code}"
        self.response.configure(text=response)
        self.checked.configure(text=display_time(checked_at) if checked_at else "—")
        self.links.configure(
            text="—" if self.link_count is None else f"{self.link_count:,} found",
            state="disabled" if self.link_count is None else "normal",
        )


class MonitorApp(ctk.CTk):
    def __init__(self, store):
        ctk.set_appearance_mode(store.appearance())
        super().__init__(fg_color=CANVAS)
        self.title(APP_NAME)
        self.minsize(940, 650)
        scale = ctk.ScalingTracker.get_window_scaling(self)
        width = max(940, min(1100, int(self.winfo_screenwidth() / scale) - 48))
        height = max(650, min(765, int(self.winfo_screenheight() / scale) - 65))
        self.geometry(f"{width}x{height}")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.store = store
        self.events = Queue()
        self.exports = Queue()
        self.monitoring = False
        self.closing = False
        self.pending = set()
        self.next_scan = None
        self.exporting = False
        self.errors = {}
        self.page = 0
        self.kind = "Found"
        self.search_after = None
        self.control_state = None
        self.history_rows = {}
        self.site_rows = {}
        self.native_buttons = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.build_header()
        self.build_websites()
        self.build_history()
        self.apply_native_theme()
        for site, state in self.store.states().items():
            self.site_rows[site].update(
                state["status"] or "Waiting", state["checked_at"], state["http_code"],
                state["response_ms"], state["link_count"],
            )
            if state["detail"]:
                self.errors[site] = state["detail"]
        self.refresh_history()
        self.refresh_controls()
        self.bind("<Control-f>", self.focus_search)
        self.after(100, self.tick)

    def build_header(self):
        header = ctk.CTkFrame(self, fg_color=HEADER, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        title = ctk.CTkFrame(header, fg_color="transparent")
        title.grid(row=0, column=0, sticky="w", padx=26, pady=15)
        label(title, APP_NAME, 27, HEADER_TEXT, bold=True).pack(anchor="w")
        label(title, "Public website checks every 120 seconds", 13, HEADER_MUTED).pack(anchor="w")
        timer = ctk.CTkFrame(header, fg_color=HEADER_CONTROL, corner_radius=6)
        timer.grid(row=0, column=1, padx=(8, 15), pady=14, sticky="e")
        self.timer_label = label(timer, color=HEADER_CAPTION, size=12, width=114)
        self.timer_label.pack(padx=12, pady=(5, 0))
        self.timer_value = label(timer, color=HEADER_TEXT, size=22, bold=True, width=114)
        self.timer_value.pack(padx=12, pady=(0, 5))
        self.toggle_button = DashboardButton(
            header, "Start monitoring", self.toggle_monitoring, background=PALE_TEAL,
            hover=TEAL_HOVER, width=15,
        )
        self.toggle_button.grid(row=0, column=2, padx=(0, 8))
        self.scan_button = DashboardButton(
            header, "Scan now", self.start_scan, background=SCAN_CONTROL, hover=HEADER_HOVER,
            width=9,
        )
        self.scan_button.grid(row=0, column=3, padx=(0, 8))
        self.theme_button = DashboardButton(
            header, "", self.toggle_appearance, background=HEADER_CONTROL,
            foreground=(HEADER_TEXT, HEADER_TEXT), hover=HEADER_HOVER, width=10,
        )
        self.theme_button.grid(row=0, column=4, padx=(0, 26))

    def toggle_appearance(self):
        mode = "Light" if ctk.get_appearance_mode() == "Dark" else "Dark"
        ctk.set_appearance_mode(mode)
        self.apply_native_theme()
        try:
            self.store.save_appearance(mode)
        except sqlite3.Error:
            LOG.exception("Could not save the appearance preference")

    def build_websites(self):
        panel = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=8, border_width=1, border_color=LINE)
        panel.grid(row=1, column=0, sticky="ew", padx=24, pady=(16, 12))
        panel.columnconfigure(0, weight=1, minsize=native_pixels(panel, 314))
        for column, width in enumerate((143, 150, 176, 87), 1):
            panel.columnconfigure(column, minsize=native_pixels(panel, width))
        label(panel, "Websites", 19, bold=True).grid(row=0, column=0, sticky="w", padx=16, pady=(8, 3))
        label(panel, f"{len(SITES)} public websites", color=MUTED).grid(
            row=0, column=1, columnspan=4, sticky="e", padx=16, pady=(8, 3),
        )
        ctk.CTkFrame(panel, fg_color=INSET, height=25, corner_radius=0).grid(
            row=1, column=0, columnspan=5, sticky="ew", padx=1,
        )
        headings = ("Website", "Status", "Response time", "Last checked", "Links")
        for column, heading in enumerate(headings):
            label(panel, heading, size=12, color=MUTED, bold=True, fg_color=INSET, height=24).grid(
                row=1, column=column, sticky="w", padx=(16, 0) if not column else 0,
            )
        for row, (site, url) in enumerate(SITES.items()):
            self.site_rows[site] = WebsiteRow(
                panel, row * 2 + 2, site, url, self.open_url, self.show_site_links,
            )
        self.issue_label = label(panel, size=12, color=MUTED, height=28)
        self.issue_label.grid(row=8, column=0, columnspan=5, sticky="ew", padx=16, pady=(0, 2))

    def build_history(self):
        panel = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=8, border_width=1, border_color=LINE)
        panel.grid(row=2, column=0, sticky="nsew", padx=24, pady=(0, 16))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        heading = ctk.CTkFrame(panel, fg_color="transparent")
        heading.grid(row=0, column=0, sticky="ew", padx=16, pady=(8, 4))
        heading.columnconfigure(0, weight=1)
        label(heading, "Website links", 19, bold=True).grid(row=0, column=0, sticky="w")
        self.tabs = {}
        for column, kind in enumerate(LINK_VIEWS, 1):
            tab = DashboardButton(heading, kind, lambda value=kind: self.set_kind(value))
            tab.grid(row=0, column=column, padx=(5, 0))
            self.tabs[kind] = tab
        self.export_button = DashboardButton(heading, "Export CSV", self.export_csv, background=INSET)
        self.export_button.grid(row=0, column=len(LINK_VIEWS) + 1, padx=(14, 0))

        self.style = style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Monitor.Treeview", font=native_font(panel, 13),
                        rowheight=native_pixels(panel, 25), borderwidth=0)
        style.configure("Monitor.Treeview.Heading", font=native_font(panel, 12, "bold"),
                        borderwidth=0, relief="flat",
                        padding=(native_pixels(panel, 6), native_pixels(panel, 4)))
        style.configure("Monitor.TCombobox", padding=native_pixels(panel, 4))

        filters = ctk.CTkFrame(panel, fg_color="transparent")
        filters.grid(row=1, column=0, sticky="ew", padx=16, pady=(1, 9))
        filters.columnconfigure(1, weight=1)
        self.search = tk.StringVar(self)
        label(filters, "Search", color=MUTED).grid(row=0, column=0, padx=(0, 7))
        self.search_entry = ctk.CTkEntry(
            filters, textvariable=self.search, border_width=1, border_color=LINE,
            fg_color=SURFACE, text_color=TEXT, height=32, font=(FONT, 13),
        )
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.search_entry.bind("<FocusIn>", lambda _event: self.search_entry.configure(border_color=TEAL))
        self.search_entry.bind("<FocusOut>", lambda _event: self.search_entry.configure(border_color=LINE))
        self.search.trace_add("write", self.queue_search)
        self.site_filter = self.add_filter(filters, 2, "Website", ("All websites", *SITES), 15)
        self.date_filter = self.add_filter(
            filters, 4, "Period", ("Any time", "Past 24 hours", "Past 7 days", "Past 30 days"), 15,
        )

        self.table = table = tk.Frame(panel, highlightthickness=1)
        table.grid(row=2, column=0, sticky="nsew", padx=16)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        columns = ("checked", "site", "label", "url")
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse",
                                 style="Monitor.Treeview", takefocus=True)
        for column, text, width, minwidth, stretch in (
            ("checked", "Detected (local time)", 180, 163, False),
            ("site", "Website", 115, 95, False),
            ("label", "Link text", 250, 115, True),
            ("url", "URL", 380, 225, True),
        ):
            self.tree.heading(column, text=text, anchor="w")
            self.tree.column(column, width=native_pixels(panel, width),
                             minwidth=native_pixels(panel, minwidth), stretch=stretch)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self.select_link)
        self.tree.bind("<Double-1>", self.open_clicked_link)
        self.tree.bind("<Return>", lambda _event: self.open_selected_link())
        self.tree.bind("<FocusIn>", lambda _event: table.configure(highlightbackground=native_color(FOCUS)))
        self.tree.bind("<FocusOut>", lambda _event: table.configure(highlightbackground=native_color(LINE)))
        vertical = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview,
                                 style="Monitor.Vertical.TScrollbar")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview,
                                   style="Monitor.Horizontal.TScrollbar")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.empty_label = label(table, color=MUTED, fg_color=SURFACE, bg_color=SURFACE)

        footer = ctk.CTkFrame(panel, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew", padx=16, pady=(4, 7))
        footer.columnconfigure(1, weight=1)
        self.history_count = label(footer, color=MUTED)
        self.history_count.grid(row=0, column=0, sticky="w", padx=(0, 13))
        self.prev_button = DashboardButton(footer, "Previous", lambda: self.move_page(-1), background=INSET)
        self.prev_button.grid(row=0, column=3, padx=(12, 0))
        self.next_button = DashboardButton(footer, "Next", lambda: self.move_page(1), background=INSET)
        self.next_button.grid(row=0, column=4, padx=(4, 0))
        self.address = tk.StringVar(self)
        url_entry = ttk.Entry(footer, textvariable=self.address, state="readonly", style="Monitor.TEntry",
                              font=native_font(footer, 13))
        url_entry.grid(row=0, column=1, sticky="ew", ipady=5, padx=(0, 6))
        self.open_button = DashboardButton(
            footer, "Open link", self.open_selected_link, background=PALE_TEAL, hover=TEAL_HOVER,
        )
        self.open_button.grid(row=0, column=2, sticky="ew")

    def apply_native_theme(self):
        dark = ctk.get_appearance_mode() == "Dark"
        self.theme_button.configure(text="Light mode" if dark else "Dark mode")
        for control in self.native_buttons:
            control.apply_colors()

        surface, inset, text, line, focus, selection = map(
            native_color, (SURFACE, INSET, TEXT, LINE, FOCUS, SELECTION),
        )
        self.table.configure(background=surface, highlightcolor=focus,
                             highlightbackground=focus if self.focus_get() == self.tree else line)
        self.tree.tag_configure("even", background=native_color(ROW_STRIPE))
        self.style.configure("Monitor.Treeview", background=surface, fieldbackground=surface,
                             foreground=text, bordercolor=line, lightcolor=surface, darkcolor=surface)
        self.style.map("Monitor.Treeview", background=[("selected", selection)],
                       foreground=[("selected", text)])
        self.style.configure("Monitor.Treeview.Heading", background=inset, foreground=text,
                             bordercolor=line, lightcolor=inset, darkcolor=inset)
        self.style.map("Monitor.Treeview.Heading", background=[("active", inset)])
        for style in ("Monitor.TCombobox", "Monitor.TEntry"):
            self.style.configure(style, background=inset, fieldbackground=surface, foreground=text,
                                 bordercolor=line, lightcolor=surface, darkcolor=surface,
                                 arrowcolor=text, selectbackground=selection, selectforeground=text)
            self.style.map(style, fieldbackground=[("readonly", surface)],
                           bordercolor=[("focus", focus)])
        for orientation in ("Horizontal", "Vertical"):
            self.style.configure(f"Monitor.{orientation}.TScrollbar", background=line,
                                 troughcolor=inset, bordercolor=inset, lightcolor=line,
                                 darkcolor=line, arrowcolor=text)
            self.style.map(f"Monitor.{orientation}.TScrollbar",
                           background=[("active", selection), ("pressed", selection)])
        for combo in (self.site_filter, self.date_filter):
            # The popup is a Tk listbox with its own colors outside the ttk field style.
            popup = self.tk.call("ttk::combobox::PopdownWindow", str(combo))
            listbox = f"{popup}.f.l"
            if self.tk.call("winfo", "exists", listbox):
                self.tk.call(listbox, "configure", "-background", surface, "-foreground", text,
                             "-selectbackground", selection, "-selectforeground", text)

    def add_filter(self, parent, column, name, choices, width):
        label(parent, name, color=MUTED).grid(row=0, column=column, padx=(15, 7))
        field = ttk.Combobox(parent, values=choices, state="readonly", width=width,
                             style="Monitor.TCombobox", font=native_font(parent, 13))
        field.current(0)
        field.grid(row=0, column=column + 1, sticky="ew")
        field.bind("<<ComboboxSelected>>", lambda _event: self.reset_history())
        return field

    def focus_search(self, _event):
        self.search_entry.focus_set()
        return "break"

    def queue_search(self, *_args):
        if self.search_after is not None:
            self.after_cancel(self.search_after)
        self.search_after = self.after(180, self.reset_history)

    def reset_history(self):
        if self.search_after is not None:
            self.after_cancel(self.search_after)
            self.search_after = None
        self.page = 0
        self.refresh_history()

    def set_kind(self, kind):
        self.kind = kind
        self.reset_history()

    def show_site_links(self, site):
        self.site_filter.set(site)
        self.date_filter.current(0)
        self.search.set("")
        self.set_kind("Found")

    def move_page(self, direction):
        self.page += direction
        self.refresh_history()

    def history_filters(self):
        site = self.site_filter.get() if self.site_filter.current() > 0 else None
        days = (None, 1, 7, 30)[self.date_filter.current()]
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat() if days else None
        return self.kind, site, self.search.get().strip(), since

    def refresh_history(self):
        colors = {"Added": (PALE_TEAL, TEAL, TEAL_HOVER), "Removed": (PALE_RED, RED, PALE_RED)}
        for kind, tab in self.tabs.items():
            active = kind == self.kind
            tab.set_colors(*(colors.get(kind, (INSET, TEXT, INSET)) if active else (SURFACE, MUTED, INSET)))
        snapshot = self.kind in ("Found", "Unchanged")
        self.tree.heading("checked", text="Last seen (local time)" if snapshot else "Detected (local time)")
        selection = self.tree.selection()
        selected = self.history_rows.get(selection[0]) if selection else None
        self.tree.delete(*self.tree.get_children())
        self.history_rows.clear()
        self.empty_label.place_forget()
        filters = self.history_filters()
        try:
            rows, count = self.store.history(*filters, page=self.page)
        except sqlite3.Error:
            LOG.exception("Could not load link history")
            rows, count = [], 0
            empty_text = "Could not load link history. See monitor.log."
        else:
            total_pages = max(1, math.ceil(count / PAGE_SIZE))
            if self.page >= total_pages:
                self.page = total_pages - 1
                self.refresh_history()
                return
            if filters[2] or filters[3]:
                empty_text = "No links match these filters."
            elif self.kind == "Found":
                empty_text = "No links found. Select Scan now to check the website again."
            elif self.kind == "Unchanged":
                empty_text = "No links in common between the last two successful checks."
            else:
                empty_text = f"No {self.kind.lower()} links recorded yet."
        for index, row in enumerate(rows):
            seen = display_time(row["checked_at"]) if row["checked_at"] else "—"
            values = (seen, row["site"], row["label"], row["url"])
            item = self.tree.insert("", "end", values=values, tags=("even",) if index % 2 else ())
            self.history_rows[item] = row
            if row == selected:
                self.tree.selection_set(item)
                self.tree.focus(item)
        if rows:
            start = self.page * PAGE_SIZE + 1
            self.history_count.configure(text=f"{start:,}–{start + len(rows) - 1:,} of {count:,} links")
        else:
            self.history_count.configure(text="0 links")
            self.empty_label.configure(text=empty_text)
            self.empty_label.place(relx=0.5, rely=0.54, anchor="center")
        self.prev_button.configure(state="normal" if self.page > 0 else "disabled")
        more = (self.page + 1) * PAGE_SIZE < count
        self.next_button.configure(state="normal" if more else "disabled")
        self.export_button.configure(state="normal" if count and not self.exporting else "disabled")
        self.select_link()

    def select_link(self, _event=None):
        selection = self.tree.selection()
        row = self.history_rows.get(selection[0]) if selection else None
        self.address.set(row["url"] if row else "")
        self.open_button.configure(state="normal" if row else "disabled")

    def open_clicked_link(self, event):
        item = self.tree.identify_row(event.y)
        if item in self.history_rows:
            self.open_url(self.history_rows[item]["url"])

    def open_selected_link(self):
        self.open_url(self.address.get())

    def open_url(self, url):
        if web_url(url) and not webbrowser.open(url):
            messagebox.showwarning(APP_NAME, "Windows could not open the default browser.", parent=self)

    def toggle_monitoring(self):
        self.monitoring = not self.monitoring
        if self.monitoring:
            self.next_scan = time.monotonic() + INTERVAL
            self.start_scan()
        else:
            self.next_scan = None
        self.refresh_controls()

    def start_scan(self):
        if self.pending or self.closing:
            return
        self.pending = set(SITES)
        self.errors.clear()
        if self.monitoring:
            self.next_scan = time.monotonic() + INTERVAL
        for site, url in SITES.items():
            self.site_rows[site].update("Checking…")
            threading.Thread(target=run_site_check, args=(self.store, self.events, site, url),
                             name=f"scan-{site}", daemon=True).start()
        self.refresh_controls()

    def refresh_controls(self):
        if self.closing:
            caption, timer = "Closing", "Finishing"
        elif self.pending:
            caption, timer = "Current check", f"{len(SITES) - len(self.pending)} of {len(SITES)}"
        elif self.monitoring:
            remaining = max(0, math.ceil(self.next_scan - time.monotonic()))
            minutes, seconds = divmod(remaining, 60)
            caption, timer = "Next check", f"{minutes:02d}:{seconds:02d}"
        else:
            caption, timer = "Monitoring", "Paused"
        if self.errors:
            site = next(name for name in SITES if name in self.errors)
            remaining = len(self.errors) - 1
            detail = f"{site}: {self.errors[site]}" + (f"  (+{remaining} more)" if remaining else "")
        else:
            detail = "Click a count in Links to see the results of that website’s last successful check."
        state = (self.monitoring, self.closing, caption, timer, detail)
        if state == self.control_state:
            return
        self.control_state = state
        self.toggle_button.configure(text="Stop monitoring" if self.monitoring else "Start monitoring",
                                     state="disabled" if self.closing else "normal")
        self.scan_button.configure(state="disabled" if self.pending or self.closing else "normal")
        self.timer_label.configure(text=caption)
        self.timer_value.configure(text=timer)
        self.issue_label.configure(text=detail)

    def tick(self):
        changed = False
        while True:
            try:
                site, scan, error = self.events.get_nowait()
            except Empty:
                break
            self.pending.discard(site)
            if error:
                self.errors[site] = error
                self.site_rows[site].update("App error")
            else:
                if scan.detail:
                    self.errors[site] = scan.detail
                count = len(scan.links) if scan.links is not None else None
                self.site_rows[site].update(
                    scan.status, scan.checked_at, scan.http_code, scan.response_ms, count,
                )
                changed = changed or scan.links is not None
        try:
            export_result = self.exports.get_nowait()
        except Empty:
            pass
        else:
            self.exporting = False
            changed = True
            if not self.closing:
                title, detail = export_result
                alert = messagebox.showinfo if title == "CSV exported" else messagebox.showerror
                alert(title, detail, parent=self)
        if self.closing and not self.pending and not self.exporting:
            self.destroy()
            return
        if changed and not self.closing:
            self.refresh_history()
        if self.monitoring and not self.pending and time.monotonic() >= self.next_scan:
            self.start_scan()
        self.refresh_controls()
        self.after(100, self.tick)

    def export_csv(self):
        path = filedialog.asksaveasfilename(
            parent=self, title="Export filtered link history", defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=f"sastra-{self.kind.lower()}-{datetime.now():%Y-%m-%d}.csv",
        )
        if not path:
            return
        filters = self.history_filters()
        self.exporting = True
        self.export_button.configure(state="disabled")
        threading.Thread(target=self.export_history, args=(path, filters),
                         name="export-history", daemon=True).start()

    def export_history(self, path, filters):
        try:
            rows = self.store.history(*filters, page=None)
            write_csv(path, rows)
        except (OSError, sqlite3.Error) as exc:
            LOG.exception("Could not export link history")
            self.exports.put(("CSV export failed", str(exc)))
        else:
            self.exports.put(("CSV exported", f"Saved {len(rows):,} links to\n{path}"))

    def close(self):
        self.closing = True
        self.monitoring = False
        self.refresh_controls()


def main(data_dir=None):
    if data_dir is None:
        data_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=data_dir / "monitor.log", encoding="utf-8", level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        store = MonitorStore(data_dir / "monitor.sqlite3")
        store.import_legacy(LEGACY_DIRS)
    except (OSError, sqlite3.Error) as exc:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(APP_NAME, f"Could not open the monitor data folder.\n\n{exc}", parent=root)
        root.destroy()
        return 1
    try:
        register_windows_notifications()
    except OSError:
        LOG.exception("Could not register Windows notifications")
    MonitorApp(store).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
