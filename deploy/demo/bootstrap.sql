-- Run with psql from deploy/demo as owner of a new dedicated database.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path = pg_catalog;
SELECT set_config('portfolio.expected_cluster', :'expected_cluster_id', true);
DO $$ BEGIN
  IF current_database() <> 'eih_portfolio'
     OR (SELECT system_identifier::text FROM pg_control_system())
        IS DISTINCT FROM current_setting('portfolio.expected_cluster')
     OR EXISTS (SELECT FROM pg_database WHERE NOT datistemplate AND datname NOT IN ('postgres','eih_portfolio'))
     OR EXISTS (SELECT FROM pg_namespace WHERE nspname NOT LIKE 'pg\_%' AND nspname NOT IN ('public','information_schema'))
     OR EXISTS (SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace)
     OR EXISTS (SELECT FROM pg_proc WHERE pronamespace = 'public'::regnamespace)
     OR EXISTS (SELECT FROM pg_type WHERE typnamespace = 'public'::regnamespace)
     OR EXISTS (SELECT FROM pg_event_trigger)
     OR EXISTS (SELECT FROM pg_default_acl)
     OR EXISTS (SELECT FROM pg_extension WHERE extname <> 'plpgsql') THEN
    RAISE EXCEPTION 'Expected a new dedicated portfolio database';
  END IF;
END $$;
CREATE ROLE eih_demo_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE eih_demo_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT eih_demo_owner TO CURRENT_USER;
REVOKE ALL ON DATABASE eih_portfolio FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE eih_portfolio TO eih_demo_reader;
CREATE SCHEMA portfolio AUTHORIZATION eih_demo_owner;
SET LOCAL ROLE eih_demo_owner;
REVOKE ALL ON SCHEMA portfolio FROM PUBLIC;
GRANT USAGE ON SCHEMA portfolio TO eih_demo_reader;
CREATE TABLE portfolio.passages (source text PRIMARY KEY, body text NOT NULL);
\copy portfolio.passages FROM 'passages.csv' WITH (FORMAT csv, HEADER true)
GRANT SELECT ON portfolio.passages TO eih_demo_reader;

CREATE TABLE portfolio.budget (
  singleton boolean PRIMARY KEY CHECK (singleton),
  minute timestamptz NOT NULL, minute_used integer NOT NULL,
  day date NOT NULL, day_used integer NOT NULL
);
INSERT INTO portfolio.budget VALUES (
  true, date_trunc('minute', now()), 0, (now() AT TIME ZONE 'UTC')::date, 0
);
-- The singleton row serializes reservations across instances and restarts.
CREATE FUNCTION portfolio.reserve() RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  m timestamptz := date_trunc('minute', statement_timestamp());
  d date := (statement_timestamp() AT TIME ZONE 'UTC')::date;
BEGIN
  UPDATE portfolio.budget SET
    minute_used = CASE WHEN minute < m THEN 1 ELSE minute_used + 1 END, minute = m,
    day_used = CASE WHEN day < d THEN 1 ELSE day_used + 1 END, day = d
  WHERE singleton AND minute <= statement_timestamp() AND day <= d
    AND (minute < m OR minute_used < 3) AND (day < d OR day_used < 30);
  RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION portfolio.reserve() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION portfolio.reserve() TO eih_demo_reader;
COMMIT;
\password eih_demo_reader
