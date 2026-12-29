"""Local stdio MCP server for SASTRA Live Monitor."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from sastrascan import APP_NAME, PAGE_SIZE, SITES, open_store, run_scan_round


def build_server(store):
    server = FastMCP(
        APP_NAME,
        instructions="Inspect public SASTRA page status and saved link changes or run one scan.",
    )
    read_local = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(annotations=read_local)
    def get_website_status() -> dict[str, object]:
        """Return the latest recorded status, response time, and link count for each SASTRA site."""
        states = store.states()
        return {
            "websites": [
                {
                    "website": site,
                    "url": url,
                    "status": states[site]["status"] or "Waiting",
                    "detail": states[site]["detail"],
                    "last_checked_utc": states[site]["checked_at"],
                    "last_success_utc": states[site]["baseline_checked_at"],
                    "response_ms": states[site]["response_ms"],
                    "http_code": states[site]["http_code"],
                    "link_count": states[site]["link_count"],
                }
                for site, url in SITES.items()
            ],
        }

    @server.tool(annotations=read_local)
    def list_links(
        view: Literal["Found", "Added", "Removed", "Unchanged"] = "Found",
        website: Literal["PWI", "Homepage", "Exam Results"] | None = None,
        search: Annotated[str, Field(max_length=500)] = "",
        since: datetime | None = None,
        page: Annotated[int, Field(ge=1, le=1_000_000)] = 1,
    ) -> dict[str, object]:
        """Read saved links by view, website, keyword, or time. Use an explicit offset in since."""
        if since and since.utcoffset() is None:
            raise ValueError("The since timestamp needs a time zone offset, such as Z for UTC.")
        cutoff = since.astimezone(timezone.utc).isoformat() if since else None
        rows, count = store.history(view, website, search.strip(), cutoff, page=page - 1)
        return {
            "view": view, "page": page, "total": count,
            "next_page": page + 1 if count > page * PAGE_SIZE else None,
            "links": [dict(row) for row in rows],
        }

    @server.tool(annotations=read_local)
    def get_scan_schedule() -> dict[str, object]:
        """Read the saved shared or per-website schedule and its next and last run times."""
        return asdict(store.schedule())

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True,
    ))
    def scan_now() -> dict[str, object]:
        """Check the three public SASTRA pages and save the results. This may send Windows alerts."""
        claim = store.claim_scan()
        if not claim:
            return {"started": False, "message": "A scan is already running or finishing."}
        events = Queue()
        run_scan_round(store, claim, events)
        errors = {}
        while not events.empty():
            site, _, error = events.get_nowait()
            if error:
                errors[site] = error
        return {"started": True, **get_website_status(), "errors": errors}

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Use a different SQLite data folder")
    args = parser.parse_args()
    build_server(open_store(args.data_dir)).run(transport="stdio")
