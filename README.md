# SASTRA Live Monitor

SASTRA Live Monitor is a Windows desktop app that checks the public SASTRA homepage, PWI page, and Exam Results page every 120 seconds. It records link changes in SQLite and alerts you when a site becomes unreachable or recovers.

## Requirements

- Windows 10 or 11.
- Python **3.10 or newer** with Tkinter and pip. Development and tests used Python **3.14.6**.
- Python packages listed in [requirements.txt](requirements.txt). Tkinter and SQLite come with the standard Windows Python installer.

## Install and launch

On GitHub, select **Code → Download ZIP**, extract it, and open PowerShell in the extracted folder. If you have Git, you can clone the repository instead.

```powershell
git clone https://github.com/nidhishv31-cpu/sastra-live-monitor.git
cd sastra-live-monitor
```

Create a virtual environment and install the dependencies. If your Python command is `python`, use it in place of `py`.

```powershell
py --version
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click **Launch SASTRA Live Monitor.cmd**, or run `.\.venv\Scripts\python.exe sastrascan.py` in PowerShell.

The app opens paused. Select **Start monitoring** for an immediate check and automatic checks while the app is open, or **Scan now** for a single check. Select **Stop monitoring** to stop scheduled checks. An active check finishes.

Select **Dark mode** in the top-right corner to switch themes, and **Light mode** to switch back. The app remembers your choice.

## History and alerts

- In the **Links** column, click a website's count, such as **206 found**, to open its **Found** tab. It shows all links from that website's last successful check. **Unchanged** shows links with the same text and URL in both of the last two successful checks. It fills in when a successful check can compare against a saved baseline.
- Select **Added** to see links that appeared or **Removed** to see links that disappeared. The website filter stays selected when you switch tabs.
- Search matches link text and URLs. Filter by website or period, then select **Export CSV** to export all matching rows from the active tab. Dashboard timestamps use local time, and CSV timestamps use UTC.
- Double-click a history row or select it and choose **Open link**. The website URLs in the status register also open in your default browser.
- Windows notifications cover link changes, the first failed check in each outage, and recovery. The app registers its notification identity for the current Windows user.
- The database and diagnostic log live in `%LOCALAPPDATA%\SASTRA Live Monitor`. On first use, the app imports any original JSON link baselines from `monitor_data` in this folder or in the adjacent `hallplan` folder. A first successful check without a saved baseline establishes one for that website.
- The scanner checks public SASTRA HTTPS pages with certificate verification enabled. Failed checks preserve the last successful link baseline.

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```
