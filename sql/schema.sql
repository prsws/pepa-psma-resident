-- Tables for PSMA's resident half, in the existing database psma. Run once, as the superuser:
--   psql -U postgres -d psma -v pw='<password for psma_resident>' -v ON_ERROR_STOP=1 -f schema.sql
-- Creates the role psma_resident and the schema resident.
-- PSMA may insert and read rows, never update or delete them. Timestamps are UTC.
-- rec_id is set by PSMA, so a record that is sent twice is stored once.

BEGIN;

CREATE ROLE psma_resident LOGIN PASSWORD :'pw';
GRANT CONNECT ON DATABASE psma TO psma_resident;

CREATE SCHEMA resident;
COMMENT ON SCHEMA resident IS 'Written by pepa-psma-resident. Append-only: the writer may insert and read, never update or delete.';
GRANT USAGE ON SCHEMA resident TO psma_resident;

CREATE TABLE resident.run (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id            uuid NOT NULL UNIQUE,
  ts                timestamptz NOT NULL,
  event             text NOT NULL CHECK (event IN ('start', 'stop', 'gap')),
  after_boot        boolean,      -- start: soon after the machine booted
  gap_since         timestamptz,  -- gap: the last pass before it
  after_clean_stop  boolean,      -- gap: PSMA had been stopped on purpose
  rebooted          boolean       -- gap: the machine restarted during it
);
COMMENT ON TABLE resident.run IS 'PSMA itself: started, stopped cleanly, or was not running for a while.';

CREATE TABLE resident.status_change (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id      uuid NOT NULL UNIQUE,
  ts          timestamptz NOT NULL,
  component   text NOT NULL,
  old_status  text NOT NULL,
  new_status  text NOT NULL,
  fact        text NOT NULL
);
CREATE INDEX status_change_component_ts ON resident.status_change (component, ts);
COMMENT ON TABLE resident.status_change IS 'Waiting, Answering, Silent: facts about a component, and what was seen.';

CREATE TABLE resident.handling_change (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id        uuid NOT NULL UNIQUE,
  ts            timestamptz NOT NULL,
  component     text NOT NULL,
  old_handling  text NOT NULL,
  new_handling  text NOT NULL,
  reason        text NOT NULL
);
CREATE INDEX handling_change_component_ts ON resident.handling_change (component, ts);
COMMENT ON TABLE resident.handling_change IS 'Normal, Repairing, Alerted, Hands-off: what PSMA is doing about a component.';

CREATE TABLE resident.repair (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id     uuid NOT NULL UNIQUE,
  ts         timestamptz NOT NULL,
  component  text NOT NULL,
  attempt    integer NOT NULL,
  event      text NOT NULL CHECK (event IN ('started', 'finished')),
  exit_code  integer,        -- finished: empty when no result was seen
  seconds    numeric(8,1),
  output     text
);
CREATE INDEX repair_component_ts ON resident.repair (component, ts);
COMMENT ON TABLE resident.repair IS 'Repair attempts. Kept apart from hands-offs, so that a repair does not read as an excuse.';

CREATE TABLE resident.hands_off (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id    uuid NOT NULL UNIQUE,  -- the id of the entry itself
  ts        timestamptz NOT NULL,  -- when PSMA saw it
  scope     text NOT NULL,         -- a component, or all
  reason    text NOT NULL,
  who       text NOT NULL,
  starts    timestamptz NOT NULL,
  ends      timestamptz NOT NULL,
  replaces  uuid                   -- the entry for the same scope that this one ends or extends
);
COMMENT ON TABLE resident.hands_off IS 'Hands-off entries, as a person made them. A newer one for the same scope replaces an older one.';

CREATE TABLE resident.alert (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rec_id      uuid NOT NULL UNIQUE,
  ts          timestamptz NOT NULL,
  event       text NOT NULL CHECK (event IN ('queued', 'sent', 'email is off')),
  mail_id     uuid NOT NULL,       -- the same for "queued" and "sent" of one email
  kind        text NOT NULL,
  components  text[] NOT NULL,
  subject     text NOT NULL
);
CREATE INDEX alert_ts ON resident.alert (ts);
COMMENT ON TABLE resident.alert IS 'Emails: written, and taken by the mail server.';

GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA resident TO psma_resident;

COMMIT;
