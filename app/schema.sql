CREATE TABLE IF NOT EXISTS files (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace uuid NOT NULL,
    client text NOT NULL,
    name text NOT NULL,
    sha256 text NOT NULL,
    content text NOT NULL,
    status text NOT NULL DEFAULT 'received' CHECK (
        status IN ('received', 'needs_review', 'approved', 'loaded', 'dead_letter')
    ),
    columns jsonb,
    preview jsonb,
    -- Demo only: how many delivery attempts of the load must fail.
    fail_times int NOT NULL DEFAULT 0,
    error text,
    rows_loaded int,
    rows_quarantined int,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace, client, sha256)
);

CREATE INDEX IF NOT EXISTS files_created ON files (created_at);

CREATE TABLE IF NOT EXISTS events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id uuid NOT NULL REFERENCES files ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    kind text NOT NULL,
    detail text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_file ON events (file_id, id);

CREATE TABLE IF NOT EXISTS client_columns (
    workspace uuid NOT NULL,
    client text NOT NULL,
    header text NOT NULL,
    target text,
    date_format text,
    PRIMARY KEY (workspace, client, header)
);

CREATE TABLE IF NOT EXISTS members (
    workspace uuid NOT NULL,
    client text NOT NULL,
    member_id text NOT NULL,
    first_name text NOT NULL,
    last_name text NOT NULL,
    birth_date date NOT NULL,
    sex text,
    email text,
    phone text,
    plan_code text,
    effective_date date NOT NULL,
    termination_date date,
    file_id uuid NOT NULL REFERENCES files ON DELETE CASCADE,
    PRIMARY KEY (workspace, client, member_id)
);
CREATE INDEX IF NOT EXISTS members_file ON members (file_id);

CREATE TABLE IF NOT EXISTS quarantine (
    file_id uuid NOT NULL REFERENCES files ON DELETE CASCADE,
    row_number int NOT NULL,
    reasons text[] NOT NULL,
    PRIMARY KEY (file_id, row_number)
);
