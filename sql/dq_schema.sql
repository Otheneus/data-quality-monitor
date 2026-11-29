-- Results of the data-quality monitor. Created idempotently by `python -m dqmon init`.
CREATE SCHEMA IF NOT EXISTS dq;

-- One row per run of the suite against one target schema.
CREATE TABLE IF NOT EXISTS dq.run (
    run_id          bigserial PRIMARY KEY,
    target_schema   text        NOT NULL,           -- dw, or dw_seeded for the seeded-error test
    started_at      timestamptz NOT NULL,
    finished_at     timestamptz,
    checks_total    integer,
    checks_failed   integer,
    checks_error    integer,
    status          text,                           -- passed | failed | error
    triggered_by    text,                           -- manual | schedule | seed-test
    gx_version      text
);

-- One row per check per run.
CREATE TABLE IF NOT EXISTS dq.check_result (
    run_id            bigint  NOT NULL REFERENCES dq.run ON DELETE CASCADE,
    check_id          text    NOT NULL,
    target_schema     text    NOT NULL,
    table_name        text    NOT NULL,
    column_name       text,
    category          text    NOT NULL,
    severity          text    NOT NULL,
    description       text    NOT NULL,
    expectation       text    NOT NULL,             -- GX expectation type
    status            text    NOT NULL,             -- passed | failed | error | skipped
    unexpected_count  bigint,                       -- offending rows (or |difference| for count/sum checks)
    element_count     bigint,
    observed_value    text,
    expected_value    text,
    sample            text,                         -- a few offending values / rows, JSON
    duration_ms       integer,
    PRIMARY KEY (run_id, check_id)
);

-- Row counts per table per run: the baseline for the volume checks.
CREATE TABLE IF NOT EXISTS dq.table_profile (
    run_id      bigint NOT NULL REFERENCES dq.run ON DELETE CASCADE,
    table_name  text   NOT NULL,
    row_count   bigint NOT NULL,
    PRIMARY KEY (run_id, table_name)
);

-- Errors injected on purpose into dw_seeded, and whether the suite caught them.
CREATE TABLE IF NOT EXISTS dq.seeded_issue (
    issue_id          text PRIMARY KEY,
    description       text NOT NULL,
    rows_affected     integer NOT NULL,
    expected_checks   text NOT NULL,                -- comma-separated check ids that should fail
    caught_by         text,                         -- check ids that did fail
    caught            boolean,
    verified_run_id   bigint REFERENCES dq.run ON DELETE SET NULL
);

-- Latest run per target, for reporting.
CREATE OR REPLACE VIEW dq.latest_result AS
SELECT r.*
FROM dq.check_result r
JOIN (SELECT target_schema, max(run_id) AS run_id FROM dq.run WHERE finished_at IS NOT NULL
      GROUP BY target_schema) l USING (target_schema, run_id);

-- Report-friendly views (read by the Power BI "Data Health" page).
CREATE OR REPLACE VIEW dq.run_report AS
SELECT run_id, target_schema, started_at, finished_at, checks_total, checks_failed, checks_error,
       status, triggered_by,
       '#' || run_id || ' ' || target_schema || ' ' || to_char(started_at, 'DD Mon HH24:MI') AS run_label,
       round(extract(epoch FROM finished_at - started_at)::numeric, 1) AS duration_s
FROM dq.run
WHERE finished_at IS NOT NULL;

CREATE OR REPLACE VIEW dq.seeded_issue_report AS
SELECT issue_id, description, rows_affected, expected_checks, caught_by, verified_run_id,
       CASE WHEN caught IS NULL THEN 'Not run' WHEN caught THEN 'Caught' ELSE 'Missed' END AS result
FROM dq.seeded_issue;
