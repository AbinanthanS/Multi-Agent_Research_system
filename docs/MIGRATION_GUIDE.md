# ResearchOS Database Migration & Maintenance Guide

## 1. Fresh Database Initialization

For a brand-new PostgreSQL 16 + `pgvector` database:

```powershell
cd ai-service
.\.venv\Scripts\alembic.exe upgrade head
```

This creates all extensions (`pgcrypto`, `vector`), authentication tables (`users`, `oauth_accounts`, `sessions`, `workspaces`, `workspace_members`), research tables (`research_projects`, `research_runs`, `agent_executions`), literature tables (`papers`, `research_run_papers`, `paper_passages`), knowledge tables (`claims`, `claim_evidence`, `research_gaps`), report tables (`reports`, `report_citations`), and evaluation tables (`benchmark_cases`, `evaluation_runs`).

---

## 2. Upgrading an Existing Legacy Installation

The `0001_researchos_schema` migration is **non-destructive and idempotent**:
- Never drops existing tables (`research_runs`, `papers`, `paper_passages`, `claims`, `claim_evidence`, `reports`).
- Uses `CREATE TABLE IF NOT EXISTS` for new tables and `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` for new columns (`research_runs.project_id`, `research_runs.owner_id`, `research_runs.version`, `claims.verification_status`, `reports.citation_audit_score`).
- Preserves all existing `pgmigrations`, `papers`, `paper_passages`, `claims`, and `reports` rows.

---

## 3. Safe Database Cleaning & Maintenance

To clean expired sessions, recover stale stuck `running` runs (> 2 hours old), remove unlinked orphaned papers, and print table row counts:

```powershell
cd ai-service
.\.venv\Scripts\python.exe -m app.database.maintenance
```
