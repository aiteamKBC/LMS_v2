-- Coach identities/grants are read from curriculum.coaches. Staff remains the
-- shared account editor. Its writes forward only the affected person's Coach
-- fields in the SAME transaction; no startup work, polling or reconciliation.
ALTER TABLE curriculum.coaches
    ADD COLUMN IF NOT EXISTS staff_user_id bigint,
    ADD COLUMN IF NOT EXISTS staff_uuid uuid,
    ADD COLUMN IF NOT EXISTS staff_status text,
    ADD COLUMN IF NOT EXISTS coach_access_enabled boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS directory_visible boolean NOT NULL DEFAULT false;

CREATE UNIQUE INDEX IF NOT EXISTS coaches_staff_user_identity_idx
    ON curriculum.coaches (staff_user_id) WHERE staff_user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS coaches_workspace_email_idx
    ON curriculum.coaches (lower(btrim(email)))
    WHERE coach_access_enabled OR directory_visible;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='curriculum.coaches'::regclass AND conname='coaches_staff_identity_fk') THEN
        ALTER TABLE curriculum.coaches ADD CONSTRAINT coaches_staff_identity_fk
            FOREIGN KEY (staff_user_id) REFERENCES enrolment."Staff_users"(id) ON DELETE SET NULL;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION curriculum.apply_coach_staff_identity(target_staff_id bigint)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    person record;
    linked_id text;
    candidate_ids text[];
    address text;
    primary_grant text;
    extras text[];
    enabled boolean;
    visible boolean;
BEGIN
    SELECT "Email","Username","Access","Access_extra",uuid," Status"
        INTO person FROM enrolment."Staff_users" WHERE id=target_staff_id;
    IF NOT FOUND THEN RETURN; END IF;
    address := lower(btrim(coalesce(person."Email", '')));
    primary_grant := lower(btrim(coalesce(person."Access", '')));
    extras := regexp_split_to_array(lower(btrim(coalesce(person."Access_extra", ''))), '\s*,\s*');
    enabled := (primary_grant='coach' OR 'coach'=ANY(extras))
        AND primary_grant<>'super-admin' AND NOT ('super-admin'=ANY(extras));
    visible := primary_grant='coach';
    SELECT id INTO linked_id FROM curriculum.coaches WHERE staff_user_id=target_staff_id FOR UPDATE;
    IF linked_id IS NULL AND NOT (enabled OR visible) THEN RETURN; END IF;
    IF address='' AND (enabled OR visible) THEN
        RAISE EXCEPTION 'A Coach account requires an email address';
    END IF;
    -- Serialise competing first-time links to the same normalised address.
    PERFORM pg_advisory_xact_lock(hashtextextended('coach-staff:' || address, 0));
    IF linked_id IS NULL THEN
        SELECT array_agg(id) INTO candidate_ids FROM curriculum.coaches WHERE lower(btrim(email))=address;
        IF coalesce(cardinality(candidate_ids), 0)>1 THEN
            RAISE EXCEPTION 'Coach identity is ambiguous; resolve the account link before granting access';
        END IF;
        linked_id := candidate_ids[1];
        IF linked_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM curriculum.coaches WHERE id=linked_id AND staff_user_id IS NOT NULL
                AND staff_user_id<>target_staff_id) THEN
            RAISE EXCEPTION 'Coach identity is already linked to a different account';
        END IF;
        IF linked_id IS NULL THEN
            linked_id := 'COACH-STAFF-' || target_staff_id;
            INSERT INTO curriculum.coaches(id,name,email,status,created_at,updated_at)
                VALUES(linked_id,coalesce(nullif(btrim(person."Username"),''),address),address,'active',now(),now());
        END IF;
    END IF;
    UPDATE curriculum.coaches SET
        staff_user_id=target_staff_id, staff_uuid=person.uuid, staff_status=person." Status",
        coach_access_enabled=enabled, directory_visible=visible, updated_at=now()
    WHERE id=linked_id;
END $$;

CREATE OR REPLACE FUNCTION curriculum.forward_coach_staff_identity()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        UPDATE curriculum.coaches SET staff_user_id=NULL, coach_access_enabled=false,
            directory_visible=false, updated_at=now() WHERE staff_user_id=OLD.id;
        RETURN OLD;
    END IF;
    IF TG_ARGV[0]='grant' THEN
        PERFORM curriculum.apply_coach_staff_identity(NEW.id);
    ELSE
        -- Editing a phone/name/status must not re-grant a revoked workspace
        -- from an old compatibility value in the shared staff record.
        UPDATE curriculum.coaches SET staff_uuid=NEW.uuid,staff_status=NEW." Status",updated_at=now()
            WHERE staff_user_id=NEW.id;
    END IF;
    -- Preserve existing curriculum display names during initial linking. A
    -- subsequent explicit name/email edit updates the linked identity only.
    IF TG_OP='UPDATE' THEN
        IF NEW."Email" IS DISTINCT FROM OLD."Email" THEN
            UPDATE curriculum.coaches SET email=lower(btrim(coalesce(NEW."Email",''))),updated_at=now()
                WHERE staff_user_id=NEW.id;
        END IF;
        IF NEW."Username" IS DISTINCT FROM OLD."Username" THEN
            UPDATE curriculum.coaches SET name=coalesce(nullif(btrim(NEW."Username"),''),email),updated_at=now()
                WHERE staff_user_id=NEW.id;
        END IF;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS coach_staff_identity_write ON enrolment."Staff_users";
CREATE TRIGGER coach_staff_identity_write
AFTER UPDATE OF "Email","Username",uuid," Status"
ON enrolment."Staff_users" FOR EACH ROW EXECUTE FUNCTION curriculum.forward_coach_staff_identity('profile');
DROP TRIGGER IF EXISTS coach_staff_identity_grant ON enrolment."Staff_users";
CREATE TRIGGER coach_staff_identity_grant AFTER INSERT OR UPDATE OF "Access","Access_extra"
ON enrolment."Staff_users" FOR EACH ROW EXECUTE FUNCTION curriculum.forward_coach_staff_identity('grant');
DROP TRIGGER IF EXISTS coach_staff_identity_delete ON enrolment."Staff_users";
CREATE TRIGGER coach_staff_identity_delete BEFORE DELETE ON enrolment."Staff_users"
FOR EACH ROW EXECUTE FUNCTION curriculum.forward_coach_staff_identity();

-- One migration-time transfer, only explicit Coach grants not linked yet.
SELECT curriculum.apply_coach_staff_identity(s.id)
FROM enrolment."Staff_users" s
WHERE (lower(btrim(s."Access"))='coach'
    OR 'coach'=ANY(regexp_split_to_array(lower(btrim(coalesce(s."Access_extra",''))), '\s*,\s*')))
    AND NOT EXISTS (SELECT 1 FROM curriculum.coaches c WHERE c.staff_user_id=s.id);
