"""Return reason analyzer: sets of returns, their notes and searches, visible only to their organization."""

from alembic import op

revision = "return_reason_analyzer_01"
down_revision = "0001"

TABLES = ("return_reasons_datasets", "return_reasons_returns", "return_reasons_searches")


def upgrade() -> None:
    op.execute("""
    CREATE TABLE return_reasons_datasets (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        return_count int NOT NULL,
        sales jsonb NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        run int NOT NULL DEFAULT 1,
        error text,
        report jsonb,
        report_run int NOT NULL DEFAULT 0,
        meaning text NOT NULL DEFAULT 'working' CHECK (meaning IN ('working', 'ready', 'failed')),
        labelling boolean NOT NULL DEFAULT false,
        label_run int NOT NULL DEFAULT 0,
        labelled int,
        label_problems text[] NOT NULL DEFAULT '{}',
        label_error text,
        briefing boolean NOT NULL DEFAULT false,
        brief_run int NOT NULL DEFAULT 0,
        brief jsonb,
        brief_report_run int,
        brief_error text,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON return_reasons_datasets (org_id, id DESC);
    CREATE TABLE return_reasons_returns (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        dataset_id uuid NOT NULL REFERENCES return_reasons_datasets ON DELETE CASCADE,
        return_id text NOT NULL,
        sku text NOT NULL,
        product text NOT NULL,
        date text NOT NULL,
        reason text NOT NULL,
        quantity numeric NOT NULL,
        refund numeric,
        unit_cost numeric,
        shipping_cost numeric,
        handling_cost numeric,
        resaleable boolean,
        cause text,
        also text[] NOT NULL DEFAULT '{}',
        source text NOT NULL DEFAULT 'rules' CHECK (source IN ('rules', 'ai', 'person')),
        labelled_by text,
        ai_read boolean NOT NULL DEFAULT false,
        embedding vector(384),
        UNIQUE (dataset_id, return_id)
    );
    CREATE INDEX ON return_reasons_returns (org_id);
    CREATE INDEX ON return_reasons_returns (dataset_id, id);
    CREATE INDEX ON return_reasons_returns (dataset_id, cause, id);
    CREATE TABLE return_reasons_searches (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        dataset_id uuid NOT NULL REFERENCES return_reasons_datasets ON DELETE CASCADE,
        query text NOT NULL,
        status text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'ready', 'failed')),
        notice text,
        found uuid[] NOT NULL DEFAULT '{}',
        found_by text[] NOT NULL DEFAULT '{}',
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON return_reasons_searches (org_id);
    CREATE INDEX ON return_reasons_searches (dataset_id, id DESC);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
