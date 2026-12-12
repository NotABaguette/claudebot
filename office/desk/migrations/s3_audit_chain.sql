-- S3 audit chain (generated from desk/store/audit.py POSTGRES_DDL; keep in sync)
CREATE TABLE IF NOT EXISTS audit_chain (
    seq         bigint PRIMARY KEY CHECK (seq >= 1),
    prev_hash   char(64) NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash        char(64) NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$'),
    event_json  text NOT NULL,
    appended_at timestamptz NOT NULL DEFAULT now()
);

-- Both functions pin search_path (pg_temp last, explicitly) and read the table through the trigger's own
-- schema, so a temporary or same-named table can never stand in for audit_chain inside the check.
CREATE OR REPLACE FUNCTION audit_chain_reject_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'audit_chain is append-only: % refused', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE OR REPLACE FUNCTION audit_chain_check_link() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    last_seq  bigint;
    last_hash char(64);
BEGIN
    EXECUTE format('SELECT seq, hash FROM %I.%I ORDER BY seq DESC LIMIT 1', TG_TABLE_SCHEMA, TG_TABLE_NAME)
        INTO last_seq, last_hash;
    IF NEW.seq <> coalesce(last_seq, 0) + 1
       OR NEW.prev_hash <> coalesce(last_hash, repeat('0', 64))
       OR NEW.hash <> encode(sha256(convert_to(NEW.prev_hash || NEW.event_json, 'UTF8')), 'hex') THEN
        RAISE EXCEPTION 'audit_chain row % does not continue the chain', NEW.seq
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER audit_chain_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_chain
    FOR EACH ROW EXECUTE FUNCTION audit_chain_reject_change();
CREATE OR REPLACE TRIGGER audit_chain_no_truncate
    BEFORE TRUNCATE ON audit_chain
    FOR EACH STATEMENT EXECUTE FUNCTION audit_chain_reject_change();
CREATE OR REPLACE TRIGGER audit_chain_link
    BEFORE INSERT ON audit_chain
    FOR EACH ROW EXECUTE FUNCTION audit_chain_check_link();

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'desk_audit_writer') THEN
        CREATE ROLE desk_audit_writer NOLOGIN;
    END IF;
END $$;
REVOKE ALL ON audit_chain FROM PUBLIC;
REVOKE ALL ON audit_chain FROM desk_audit_writer;
GRANT SELECT, INSERT ON audit_chain TO desk_audit_writer;
