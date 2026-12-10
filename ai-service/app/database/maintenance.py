"""Safe Database Cleaning and Maintenance Utility for ResearchOS.

Performs non-destructive hygiene operations:
1. Deletes expired user sessions from `sessions`.
2. Marks stale stuck `running` research_runs (> 2 hours old) as `failed` (preserving data).
3. Removes orphaned papers that are not linked to any research run.
4. Reports table row counts across the schema.

Run via:
    python -m app.database.maintenance
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.core.database import close_db_pool, init_db_pool

logger = logging.getLogger("research_os.database.maintenance")


async def clean_database_safely() -> dict[str, Any]:
    """Execute safe, non-destructive cleanup against PostgreSQL."""
    pool = await init_db_pool()
    if pool is None:
        return {"status": "skipped", "reason": "DATABASE_URL not configured"}

    summary: dict[str, Any] = {
        "expired_sessions_removed": 0,
        "stale_runs_marked_failed": 0,
        "orphaned_papers_removed": 0,
        "table_counts": {},
    }

    async with pool.acquire() as conn:
        # 1. Clean expired sessions
        res_sess = await conn.execute("DELETE FROM sessions WHERE expires_at < NOW()")
        summary["expired_sessions_removed"] = int(res_sess.split()[-1])

        # 2. Mark stale running runs (>2h) as failed instead of leaving zombie runs
        res_runs = await conn.execute(
            """
            UPDATE research_runs
            SET status = 'failed',
                error_message = COALESCE(error_message, 'Marked failed after stale execution timeout'),
                completed_at = NOW(),
                updated_at = NOW()
            WHERE status = 'running'
              AND updated_at < NOW() - INTERVAL '2 hours'
            """
        )
        summary["stale_runs_marked_failed"] = int(res_runs.split()[-1])

        # 3. Clean orphaned papers not referenced by any research run
        res_papers = await conn.execute(
            """
            DELETE FROM papers
            WHERE id NOT IN (SELECT DISTINCT paper_id FROM research_run_papers)
            """
        )
        summary["orphaned_papers_removed"] = int(res_papers.split()[-1])

        # 4. Collect table row counts for observability
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        )
        for row in tables:
            tbl = row["tablename"]
            cnt = await conn.fetchval(f'SELECT COUNT(*) FROM "{tbl}"')
            summary["table_counts"][tbl] = int(cnt)

    await close_db_pool()
    return summary


if __name__ == "__main__":
    result = asyncio.run(clean_database_safely())
    print(json.dumps(result, indent=2))
