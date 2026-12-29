"""Recurring scan timing and Windows Task Scheduler integration."""

import getpass
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter


DEFAULT_CRON = "0 9 * * 1-5"
DEFAULT_TIME_ZONE = "Asia/Kolkata"
INTERVAL_UNITS = ("minutes", "hours", "days")
TASK_NAME = f"SASTRA Live Monitor ({getpass.getuser()})"


def next_interval_run(value, unit, now, next_run_at=None):
    if type(value) is not int or value < 1:
        raise ValueError("Enter a whole number greater than zero.")
    if unit not in INTERVAL_UNITS:
        raise ValueError("Choose minutes, hours, or days.")
    now = now.astimezone(timezone.utc)
    try:
        interval = timedelta(**{unit: value})
        if not next_run_at:
            return (now + interval).isoformat()
        scheduled = datetime.fromisoformat(next_run_at).astimezone(timezone.utc)
        # Preserve the original cadence after wake-up or a delayed check.
        steps = max(0, (now - scheduled) // interval + 1)
        return (scheduled + interval * steps).isoformat()
    except OverflowError as exc:
        raise ValueError("Enter a shorter interval.") from exc


@dataclass(frozen=True)
class SiteInterval:
    site: str
    enabled: bool
    interval_value: int
    interval_unit: str = "minutes"
    next_run_at: str | None = None
    last_run_at: str | None = None

    def cadence(self):
        return self.interval_value, self.interval_unit

    def next_after(self, now):
        return next_interval_run(self.interval_value, self.interval_unit, now, self.next_run_at)

    def due(self, now):
        return self.enabled and self.next_run_at is not None and datetime.fromisoformat(self.next_run_at) <= now


@dataclass(frozen=True)
class ScanSchedule:
    enabled: bool = False
    expression: str = DEFAULT_CRON
    time_zone: str = DEFAULT_TIME_ZONE
    background: bool = False
    next_run_at: str | None = None
    last_run_at: str | None = None
    interval_value: int | None = None
    interval_unit: str = "minutes"
    by_website: bool = False
    site_intervals: tuple[SiteInterval, ...] = ()

    def cadence(self):
        if self.by_website:
            return "by_website", tuple((entry.site, entry.enabled, entry.cadence()) for entry in self.site_intervals)
        if self.interval_value is not None:
            return "interval", self.interval_value, self.interval_unit
        return "cron", self.expression, self.time_zone

    def zone(self):
        try:
            return ZoneInfo(self.time_zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Enter an IANA time zone, such as Asia/Kolkata or UTC.") from exc

    def next_after(self, now):
        """Return the first shared occurrence strictly after now as a UTC timestamp."""
        zone = self.zone()
        if self.interval_value is not None:
            return next_interval_run(self.interval_value, self.interval_unit, now, self.next_run_at)
        fields = self.expression.split()
        if len(self.expression) > 120 or len(fields) != 5:
            raise ValueError("Enter five cron fields for minute, hour, day, month, and weekday.")
        try:
            next_run = croniter(" ".join(fields), now.astimezone(zone)).get_next(datetime)
        except (ValueError, OverflowError) as exc:
            raise ValueError("This cron expression has no valid next run. Check its fields.") from exc
        return next_run.astimezone(timezone.utc).isoformat()

    def due(self, now):
        return self.enabled and self.next_run_at is not None and datetime.fromisoformat(self.next_run_at) <= now

    def format_time(self, timestamp):
        moment = datetime.fromisoformat(timestamp).astimezone(self.zone())
        return moment.strftime("%a, %d %b %Y at %H:%M")


def windows_task_command(*args):
    if sys.platform != "win32":
        raise OSError("Background schedules require Windows Task Scheduler.")
    try:
        result = subprocess.run(
            ["schtasks.exe", *args], capture_output=True, text=True, errors="replace",
            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("Windows Task Scheduler did not respond.") from exc
    return result


def configure_background_task(enabled, script, data_dir):
    """Create or remove only this account's scheduled monitor task."""
    if enabled:
        python = Path(sys.executable).with_name("pythonw.exe")
        if not python.is_file():
            raise OSError("Windows Python needs pythonw.exe to run this schedule in the background.")
        arguments = subprocess.list2cmdline([str(script), "--scheduled", "--data-dir", str(data_dir)])
        start = (datetime.now().astimezone() + timedelta(minutes=1)).isoformat(timespec="seconds")
        account = os.environ.get("USERDOMAIN", ".") + "\\" + getpass.getuser()
        definition = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Check for a due SASTRA Live Monitor scan.</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition><Interval>PT1M</Interval></Repetition>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Monitor">
      <UserId>{escape(account)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT4M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Monitor">
    <Exec>
      <Command>{escape(str(python))}</Command>
      <Arguments>{escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>"""
        with TemporaryDirectory(dir=data_dir, prefix="task-registration-") as temp:
            path = Path(temp) / "task.xml"
            path.write_text(definition, encoding="utf-16")
            result = windows_task_command("/Create", "/TN", TASK_NAME, "/XML", str(path), "/F")
    else:
        result = windows_task_command("/Delete", "/TN", TASK_NAME, "/F")
        if result.returncode and windows_task_command("/Query", "/TN", TASK_NAME).returncode:
            return
    if result.returncode:
        raise OSError((result.stderr or result.stdout).strip() or "Windows rejected the scheduled task.")
