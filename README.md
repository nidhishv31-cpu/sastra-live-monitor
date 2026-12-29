# SASTRA Live Monitor

SASTRA Live Monitor is a Windows desktop app that checks the public SASTRA homepage, PWI page, and Exam Results page. The React and TypeScript dashboard runs in Electron and connects to the Python monitor over local stdio. It shows site status, response times, and link changes stored in SQLite.

## Requirements

- Windows 10 or 11.
- Python **3.10 or newer** with Tkinter and pip. Development and tests used Python **3.14.6**.
- Node.js **22.12 or newer** with npm for the Electron dashboard. Development and builds used Node.js **24.18.0** and npm **11.16.0**.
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
npm.cmd --prefix desktop ci
npm.cmd --prefix desktop run setup:desktop
npm.cmd --prefix desktop run build
```

Double-click **Launch SASTRA Live Monitor.cmd**, or run `npm.cmd --prefix desktop start` in PowerShell.

The classic Python window is also available through `.\.venv\Scripts\python.exe sastrascan.py`. Both interfaces use the same SQLite data folder.

On a fresh installation the app opens paused. Select **Start monitoring** for an immediate check and automatic checks every 120 seconds while the app is open, or **Scan now** for a single check. Select **Stop monitoring** to pause the 120-second cycle. An active check finishes.

Use the moon or sun button in the top-right corner to switch themes. The app remembers your choice.

On **Overview**, select a website name to see the separate **Added** and **Removed** lists from its latest check. Select a bar in the 24-hour timeline to see that website’s changes from an earlier check. Select an added or removed count to open the full list for that check. The timeline starts with the most recent saved status for each website when you first upgrade.

## Schedule scans

1. Select **Schedule** in the sidebar and turn on **Enable scheduled scans**.
2. Pick **By website** to give each site its own interval. For example, set **Homepage** to **5 minutes** and **Exam Results** to **2 minutes**. Use the switch beside each site to include it in scheduled scans. To use one interval for all three sites, select **Every**.
3. Set the time zone for the preview and select **Save schedule**.

Intervals accept a whole number in **Minutes**, **Hours**, or **Days**. With **By website**, each website shows its own next run, and scheduled checks scan only the websites that are due. If multiple websites are due together, they run in parallel. A day is an elapsed period of 24 hours, and the first scan runs after the interval you enter.

For a shared schedule at calendar times, select **Cron expression**. For example, `0 9 * * 1-5` runs at 09:00 Monday through Friday in the selected IANA time zone.

The saved schedule replaces the 120-second cycle until you disable it. **Scan now** checks all three websites. To pause scheduled scans, clear **Enable scheduled scans** and save.

For background scans, check **Run when the app is closed**. The app registers a task under your Windows account. Your PC must be awake and you must be signed in. After a missed run, the next available check runs once and resumes the schedule. With the background option off, scheduled checks run while the app is open. [Windows Task Scheduler documentation](https://learn.microsoft.com/en-us/windows/win32/taskschd/time-trigger-example--xml-)

## Connect to Codex over MCP

Install the updated dependencies from `requirements.txt`, then choose **Codex MCP** in the sidebar.

- Select **PowerShell**, then **Copy command** and run the copied command. The app generates absolute paths to the Python environment and MCP server.
- Select **TOML**, then **Copy TOML** to add the server directly to `~/.codex/config.toml`. This is an alternative to running the command.

If you already have the Codex CLI, you can also run this from the project folder.

```powershell
$pythonPath = (Resolve-Path .\.venv\Scripts\python.exe).Path
$mcpPath = (Resolve-Path .\sastra_mcp.py).Path
codex mcp add sastra-live-monitor -- $pythonPath $mcpPath
codex mcp list
```

Start a new Codex session. Try “Show the latest SASTRA website status” or “List the latest added links for Homepage.” The server uses local stdio and the dashboard’s SQLite database. The desktop window can be closed. [Codex MCP setup guide](https://developers.openai.com/codex/mcp)

| MCP tool | What it does |
| --- | --- |
| `get_website_status` | Reads the most recent check for each website. |
| `list_links` | Reads Found, Added, Removed, or Unchanged links with optional website, search, and time filters. |
| `get_scan_schedule` | Reads the saved schedule, including each website's next and last runs when using **By website**. |
| `scan_now` | Starts one check and saves the results. It may send Windows notifications. |

## History and alerts

- Select a website on **Overview**, then click its **found** count to open the **Found** view. It shows all links from that website's last successful check. **Unchanged** shows links with the same text and URL in both of the last two successful checks. It fills in when a successful check can compare against a saved baseline.
- Select **Added** to see links that appeared or **Removed** to see links that disappeared. The website filter stays selected when you switch tabs.
- Search matches link text and URLs. Filter by website or period, then select **Export CSV** to export all matching rows from the active tab. Dashboard timestamps use local time, and CSV timestamps use UTC.
- Click a link in the history table or the website address in the check inspector to open it in your default browser.
- Windows notifications cover link changes, the first failed check in each outage, and recovery. The app registers its notification identity for the current Windows user.
- The database and diagnostic log live in `%LOCALAPPDATA%\SASTRA Live Monitor`. On first use, the app imports any original JSON link baselines from `monitor_data` in this folder or in the adjacent `hallplan` folder. A first successful check without a saved baseline establishes one for that website.
- The scanner checks public SASTRA HTTPS pages with certificate verification enabled. Failed checks preserve the last successful link baseline.

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m unittest -v
npm.cmd --prefix desktop run build
```
