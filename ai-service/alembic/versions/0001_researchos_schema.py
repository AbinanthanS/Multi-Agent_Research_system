"""ResearchOS canonical schema initialization and safe legacy upgrade.

Revision ID: 0001_researchos_schema
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0001_researchos_schema"
down_revision = None
branch_labels = None
depends_on = None

_STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS pgcrypto",
    "CREATE EXTENSION IF NOT EXISTS vector",
    # 1. Authentication & Workspaces
    """
    CREATE TABLE IF NOT EXISTS users (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        email VARCHAR(255) NOT NULL UNIQUE,
        full_name VARCHAR(255),
        picture TEXT,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        is_superuser BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_users_email ON users (email)",
    """
    CREATE TABLE IF NOT EXISTS oauth_accounts (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        provider VARCHAR(50) NOT NULL DEFAULT 'google',
        provider_user_id VARCHAR(255) NOT NULL,
        access_token TEXT,
        refresh_token TEXT,
        expires_at INTEGER,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT uq_oauth_provider_uid UNIQUE (provider, provider_user_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_oauth_accounts_user_id ON oauth_accounts (user_id)",
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        session_token VARCHAR(255) NOT NULL UNIQUE,
        user_agent TEXT,
        ip_address VARCHAR(64),
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_sessions_user_id ON sessions (user_id)",
    "CREATE INDEX IF NOT EXISTS ix_sessions_token ON sessions (session_token)",
    """
    CREATE TABLE IF NOT EXISTS workspaces (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        slug VARCHAR(100) NOT NULL UNIQUE,
        name VARCHAR(255) NOT NULL,
        description TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_workspaces_slug ON workspaces (slug)",
    """
    CREATE TABLE IF NOT EXISTS workspace_members (
        workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role VARCHAR(50) NOT NULL DEFAULT 'member',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (workspace_id, user_id)
    )
    """,
    # 2. Projects & Research Runs
    """
    CREATE TABLE IF NOT EXISTS research_projects (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        title VARCHAR(255) NOT NULL,
        description TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_research_projects_workspace_id ON research_projects (workspace_id)",
    """
    CREATE TABLE IF NOT EXISTS research_runs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        project_id UUID REFERENCES research_projects(id) ON DELETE SET NULL,
        owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
        question TEXT NOT NULL,
        status VARCHAR(50) NOT NULL DEFAULT 'pending',
        version INTEGER NOT NULL DEFAULT 1,
        filters JSONB NOT NULL DEFAULT '{}'::jsonb,
        started_at TIMESTAMPTZ,
        completed_at TIMESTAMPTZ,
        error_message TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT check_research_run_status CHECK (
            status IN ('pending', 'running', 'completed', 'failed', 'cancelled')
        )
    )
    """,
    "ALTER TABLE research_runs ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES research_projects(id) ON DELETE SET NULL",
    "ALTER TABLE research_runs ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES users(id) ON DELETE SET NULL",
    "ALTER TABLE research_runs ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1",
    "CREATE INDEX IF NOT EXISTS ix_research_runs_project_id ON research_runs (project_id)",
    "CREATE INDEX IF NOT EXISTS ix_research_runs_owner_id ON research_runs (owner_id)",
    """
    CREATE TABLE IF NOT EXISTS agent_executions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id UUID NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
        agent_name VARCHAR(100) NOT NULL,
        status VARCHAR(50) NOT NULL DEFAULT 'pending',
        input_payload JSONB,
        output_payload JSONB,
        error_message TEXT,
        tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        started_at TIMESTAMPTZ,
        completed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_agent_executions_run_id ON agent_executions (run_id)",
    # 3. Literature & Passages
    """
    CREATE TABLE IF NOT EXISTS papers (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        source VARCHAR(50) NOT NULL,
        source_id VARCHAR(255),
        doi VARCHAR(255),
        title TEXT NOT NULL,
        abstract TEXT,
        authors JSONB NOT NULL DEFAULT '[]'::jsonb,
        published_year INTEGER,
        url TEXT,
        pdf_url TEXT,
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT papers_source_source_id_unique UNIQUE (source, source_id),
        CONSTRAINT papers_doi_unique UNIQUE (doi),
        CONSTRAINT check_published_year CHECK (
            published_year IS NULL OR published_year BETWEEN 1000 AND 9999
        )
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS research_run_papers (
        run_id UUID NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
        paper_id UUID NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
        relevance_score NUMERIC(5, 4),
        discovery_source VARCHAR(100),
        added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (run_id, paper_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_research_run_papers_paper_id ON research_run_papers (paper_id)",
    """
    CREATE TABLE IF NOT EXISTS paper_passages (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        paper_id UUID NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
        passage_index INTEGER NOT NULL,
        text TEXT NOT NULL,
        page_number INTEGER,
        section VARCHAR(255),
        embedding vector(768),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT paper_passages_paper_index_unique UNIQUE (paper_id, passage_index),
        CONSTRAINT check_page_number CHECK (page_number IS NULL OR page_number > 0)
    )
    """,
    "ALTER TABLE paper_passages ADD COLUMN IF NOT EXISTS embedding vector(768)",
    "CREATE INDEX IF NOT EXISTS ix_paper_passages_paper_id ON paper_passages (paper_id)",
    """
    CREATE INDEX IF NOT EXISTS idx_paper_passages_embedding_hnsw
        ON paper_passages USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
        WHERE embedding IS NOT NULL
    """,
    # 4. Scientific Knowledge (Claims, Evidence, Gaps)
    """
    CREATE TABLE IF NOT EXISTS claims (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id UUID NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
        claim_text TEXT NOT NULL,
        claim_type VARCHAR(100),
        verification_status VARCHAR(50) NOT NULL DEFAULT 'unverified',
        confidence NUMERIC(5, 4),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT check_confidence CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
        CONSTRAINT check_verification_status CHECK (
            verification_status IN (
                'supported', 'partially_supported', 'contradicted',
                'insufficient_evidence', 'unverified'
            )
        )
    )
    """,
    "ALTER TABLE claims ADD COLUMN IF NOT EXISTS verification_status VARCHAR(50) NOT NULL DEFAULT 'unverified'",
    "CREATE INDEX IF NOT EXISTS ix_claims_run_id ON claims (run_id)",
    """
    CREATE TABLE IF NOT EXISTS claim_evidence (
        claim_id UUID NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
        passage_id UUID NOT NULL REFERENCES paper_passages(id) ON DELETE CASCADE,
        support_type VARCHAR(50) NOT NULL,
        explanation TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (claim_id, passage_id),
        CONSTRAINT check_support_type CHECK (
            support_type IN ('supporting', 'contradicting', 'contextual')
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_claim_evidence_passage_id ON claim_evidence (passage_id)",
    """
    CREATE TABLE IF NOT EXISTS research_gaps (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id UUID NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
        gap_type VARCHAR(100) NOT NULL,
        title VARCHAR(255) NOT NULL,
        description TEXT NOT NULL,
        suggested_direction TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_research_gaps_run_id ON research_gaps (run_id)",
    # 5. Reports & Citations
    """
    CREATE TABLE IF NOT EXISTS reports (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id UUID NOT NULL REFERENCES research_runs(id) ON DELETE CASCADE,
        version INTEGER NOT NULL DEFAULT 1,
        title TEXT NOT NULL,
        markdown_content TEXT NOT NULL,
        structured_content JSONB,
        citation_audit_score NUMERIC(5, 4),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT reports_run_version_unique UNIQUE (run_id, version)
    )
    """,
    "ALTER TABLE reports ADD COLUMN IF NOT EXISTS citation_audit_score NUMERIC(5, 4)",
    "CREATE INDEX IF NOT EXISTS ix_reports_run_id ON reports (run_id)",
    """
    CREATE TABLE IF NOT EXISTS report_citations (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        report_id UUID NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
        paper_id UUID NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
        passage_id UUID REFERENCES paper_passages(id) ON DELETE SET NULL,
        citation_index INTEGER NOT NULL,
        inline_tag VARCHAR(50) NOT NULL,
        verified BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_report_citations_report_id ON report_citations (report_id)",
    "CREATE INDEX IF NOT EXISTS ix_report_citations_paper_id ON report_citations (paper_id)",
    # 6. Evaluation & Benchmarking
    """
    CREATE TABLE IF NOT EXISTS benchmark_cases (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        dataset_version VARCHAR(50) NOT NULL DEFAULT 'v1.0.0',
        case_key VARCHAR(100) NOT NULL UNIQUE,
        question TEXT NOT NULL,
        ground_truth JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_runs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        experiment_id VARCHAR(20) NOT NULL,
        dataset_version VARCHAR(50) NOT NULL,
        model_name VARCHAR(100) NOT NULL,
        prompt_version VARCHAR(50) NOT NULL,
        configuration JSONB NOT NULL DEFAULT '{}'::jsonb,
        metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_evaluation_runs_experiment_id ON evaluation_runs (experiment_id)",
]


def upgrade() -> None:
    for stmt in _STATEMENTS:
        op.execute(stmt.strip())


def downgrade() -> None:
    for tbl in (
        "evaluation_runs",
        "benchmark_cases",
        "report_citations",
        "research_gaps",
        "agent_executions",
        "workspace_members",
        "research_projects",
        "workspaces",
        "sessions",
        "oauth_accounts",
        "users",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl}")
