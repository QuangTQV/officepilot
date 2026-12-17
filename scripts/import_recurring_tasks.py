"""Import HR's recurring task checklist ("Danh sách công việc") from an XLSX workbook.

Reads every sheet that has a "Tần suất" column (default sheets: "hành chính" and
"nhân sự"), maps each frequency to a reminder rule and adds tasks whose title is not
already in the checklist. Nothing is overwritten. Use --dry-run to preview.

    python scripts/import_recurring_tasks.py --input "Công việc hành chính nhân sự.xlsx"
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select

from apps.core.app.db import SessionLocal
from apps.core.app.models.hr import RecurringTask
from apps.core.app.services.audit import append_audit
from apps.core.app.services.recurring_tasks import describe_rule, rows_from_sheet

SHEET_CATEGORIES = {"hành chính": "hanh_chinh", "nhân sự": "nhan_su"}


def load_tasks(path: Path) -> list[dict[str, Any]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    tasks: list[dict[str, Any]] = []
    for sheet in workbook.worksheets:
        category = SHEET_CATEGORIES.get(sheet.title.strip().casefold())
        if category is None:
            continue
        tasks.extend(rows_from_sheet(list(sheet.iter_rows(values_only=True)), category))
    return tasks


async def import_tasks(tasks: list[dict[str, Any]], *, dry_run: bool) -> tuple[int, int]:
    async with SessionLocal() as session:
        existing = {
            (row.category, " ".join(row.title.casefold().split()))
            for row in (await session.scalars(select(RecurringTask))).all()
        }
        added = skipped = 0
        for task in tasks:
            key = (task["category"], " ".join(task["title"].casefold().split()))
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            added += 1
            row = RecurringTask(id=uuid.uuid4(), lead_days=0, active=True, **task)
            print(f"+ [{task['category']}] {describe_rule(row)}: {task['title']}")
            if not dry_run:
                session.add(row)
        if not dry_run and added:
            await session.flush()
            await append_audit(
                session,
                action="recurring_tasks_imported",
                object_type="recurring_task",
                object_id="bulk",
                metadata={"added": added, "skipped": skipped},
                ip_or_channel="cli",
            )
            await session.commit()
        return added, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="Import recurring HCNS tasks from XLSX")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    tasks = load_tasks(args.input)
    added, skipped = asyncio.run(import_tasks(tasks, dry_run=args.dry_run))
    verb = "Sẽ thêm" if args.dry_run else "Đã thêm"
    print(f"{verb} {added} việc; bỏ qua {skipped} việc đã có.")


if __name__ == "__main__":
    main()
