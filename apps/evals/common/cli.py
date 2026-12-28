"""``python -m apps.evals purge``: delete runs past the retention period."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from apps.evals.common import storage
from apps.evals.common.config import load_config


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "purge", help="Delete runs older than the retention period, with their files."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Report what would be deleted; delete nothing."
    )
    parser.set_defaults(handler=purge)


def purge(args: argparse.Namespace) -> int:
    """Exit 1 if any run could not be purged, else 0."""
    config = load_config()
    cutoff = datetime.now(timezone.utc) - timedelta(days=config.thresholds.report.retention_days)
    limits = config.limits
    stuck_cutoff = cutoff - timedelta(seconds=limits.max_calls_per_run * limits.max_call_s)
    result = storage.open_store().purge(cutoff, stuck_cutoff, dry_run=args.dry_run)
    verb = "Would purge" if args.dry_run else "Purged"
    print(
        f"{verb} {result.runs_purged} runs, {result.files_deleted} files and "
        f"{result.extcalls_deleted} call-log entries "
        f"older than {cutoff.isoformat()}; {result.runs_failed} runs failed."
    )
    return 1 if result.runs_failed else 0
