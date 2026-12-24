#!/usr/bin/env bash
set -euo pipefail
repo_root=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo_root"
validation_dir=$(mktemp -d)
container_name="ai-cas-schema-check-$$"
cleanup() {
  docker rm -f "$container_name" >/dev/null 2>&1 || true
  rm -rf "$validation_dir"
}
trap cleanup EXIT

dotnet build backend/AiCompetency.Api --configuration Release --no-restore -p:UseSharedCompilation=false --verbosity quiet > "$validation_dir/build.log" 2>&1 || { cat "$validation_dir/build.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext --idempotent --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/schema.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext 0 UseIdentitySubjectIds --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/baseline.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext UseIdentitySubjectIds AddCompetencyCatalog --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/catalog.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AddCompetencyCatalog AddQuestionTaxonomy --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/taxonomy.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AddQuestionTaxonomy AlignCvDraftRubricWithThesis --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/rubric.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AlignCvDraftRubricWithThesis PublishCvFrameworkV1 --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/release.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext PublishCvFrameworkV1 RecordExpertReviewOfCvV1 --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/review.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext RecordExpertReviewOfCvV1 AddParallelTestBranch --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/testbranch.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AddParallelTestBranch PublishTestLevelMappingV1 --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/levels.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext PublishTestLevelMappingV1 AddCvIntake --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/cvintake.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AddCvIntake AddCvAnnotation --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/annotation.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context ApplicationDbContext AddCvAnnotation AddCvPredictions --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/predictions.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }
dotnet ef migrations script --context VaultDbContext --idempotent --project backend/AiCompetency.Api --configuration Release --no-build --output "$validation_dir/vault.sql" > "$validation_dir/ef.log" 2>&1 || { cat "$validation_dir/ef.log"; exit 1; }

docker run --rm --detach --network none --tmpfs /var/lib/postgresql/data:rw,size=512m --name "$container_name" -e POSTGRES_PASSWORD=schema-validation postgres:16 > /dev/null
for attempt in {1..30}; do
  if docker exec "$container_name" pg_isready -U postgres >/dev/null 2>&1; then break; fi
  sleep 1
done
run_sql() {
  local database=$1
  if ! docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d "$database" > "$validation_dir/sql.log" 2>&1; then
    cat "$validation_dir/sql.log"
    return 1
  fi
}
run_sql postgres < "$validation_dir/schema.sql"
run_sql postgres < "$validation_dir/schema.sql"
run_sql postgres < "$validation_dir/vault.sql"
run_sql postgres < "$validation_dir/vault.sql"
run_sql postgres <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM cv_consent_forms WHERE version = 'consent-v1-draft' AND status = 'Draft' AND NOT is_active
      AND retention_months = 24 AND body_vi LIKE '%{retention_months}%')
      OR (SELECT count(*) FROM cv_consent_forms WHERE is_active) <> 0
      OR (SELECT nextval(pg_get_serial_sequence('cv_consent_forms', 'id'))) <= 1 THEN
    RAISE EXCEPTION 'Consent form seed, activation or sequence is incorrect';
  END IF;
  BEGIN
    UPDATE cv_consent_forms SET is_active = true WHERE version = 'consent-v1-draft';
    RAISE EXCEPTION 'Draft consent form was allowed to become active';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO cv_documents (id, pseudo_id, source, is_synthetic, status, format, quality_flags, auto_inference_allowed, attempts, created_at)
    VALUES (gen_random_uuid(), gen_random_uuid(), 'A', true, 'Pending', 'pdf', '[]', false, 0, now());
    RAISE EXCEPTION 'A synthetic CV was accepted as source A';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO cv_documents (id, pseudo_id, source, is_synthetic, status, format, quality_flags, auto_inference_allowed, attempts, created_at)
    VALUES (gen_random_uuid(), gen_random_uuid(), 'A', false, 'Ready', 'pdf', '[]', true, 1, now());
    RAISE EXCEPTION 'A ready CV without text or preprocessing version was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO cv_documents (id, pseudo_id, source, is_synthetic, status, format, quality_flags, auto_inference_allowed, attempts, created_at,
                              text, preprocessing_version, processed_at)
    VALUES (gen_random_uuid(), gen_random_uuid(), 'A', false, 'NeedsReview', 'pdf', '[]', true, 1, now(), 'x', 'pp-v1', now());
    RAISE EXCEPTION 'Automatic inference was allowed for a CV that needs review';
  EXCEPTION WHEN check_violation THEN NULL; END;
  INSERT INTO vault.cv_subjects (pseudo_id, user_id, created_at) VALUES ('00000000-0000-0000-0000-000000000001', 'u1', now());
  INSERT INTO vault.cv_files (document_id, pseudo_id, object_key, original_file_name, content_type, size_bytes, sha256, uploaded_at, purge_after)
  VALUES ('00000000-0000-0000-0000-0000000000d1', '00000000-0000-0000-0000-000000000001', 'k1', 'cv.pdf', 'application/pdf', 10, 'h', now(), now());
  BEGIN
    INSERT INTO vault.cv_pii_entities (document_id, entity_type, token, start_offset, end_offset, value, detector)
    VALUES ('00000000-0000-0000-0000-0000000000d1', 'SALARY', '[SALARY]', 0, 8, 'x', 't');
    RAISE EXCEPTION 'An unknown PII type was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    DELETE FROM vault.cv_subjects WHERE user_id = 'u1';
    RAISE EXCEPTION 'A subject with files was deleted';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  INSERT INTO vault.cv_subjects (pseudo_id, user_id, created_at) VALUES ('00000000-0000-0000-0000-000000000002', 'u2', now());
  INSERT INTO vault.integration_reports (id, pseudo_id, cv_id, cv_prediction_id, test_session_id, rules_version, per_group, created_at)
  VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000000d2',
          '00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-0000000000f2', 'int-v1', '[]', now());
  BEGIN
    INSERT INTO vault.integration_reports (id, pseudo_id, cv_id, cv_prediction_id, test_session_id, rules_version, per_group, created_at)
    VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000000d2',
            '00000000-0000-0000-0000-0000000000e2', '00000000-0000-0000-0000-0000000000f2', 'int-v1', '[]', now());
    RAISE EXCEPTION 'Two integrated reports for one pair and rule were accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  DELETE FROM vault.cv_subjects WHERE user_id = 'u2';
  IF EXISTS (SELECT 1 FROM vault.integration_reports) THEN
    RAISE EXCEPTION 'Removing the account link left an integrated report behind';
  END IF;
  INSERT INTO vault.cv_consents (user_id, form_version, text_sha256, confirmations, retention_months, accepted_at, withdrawn_at)
  VALUES ('u1', 'v', 'h', '[]', 24, now(), now()), ('u1', 'v', 'h', '[]', 24, now(), NULL);
  BEGIN
    INSERT INTO vault.cv_consents (user_id, form_version, text_sha256, confirmations, retention_months, accepted_at)
    VALUES ('u1', 'v', 'h', '[]', 24, now());
    RAISE EXCEPTION 'Two active consents to one form version were accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  INSERT INTO vault.cv_audit_log (occurred_at, actor_role, action, purpose) VALUES (now(), 'system', 'check', 'data_management');
  BEGIN
    UPDATE vault.cv_audit_log SET purpose = 'edited';
    RAISE EXCEPTION 'The audit log accepted an update';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE '%append-only%' THEN RAISE; END IF;
  END;
  BEGIN
    DELETE FROM vault.cv_audit_log;
    RAISE EXCEPTION 'The audit log accepted a delete';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE '%append-only%' THEN RAISE; END IF;
  END;
  BEGIN
    TRUNCATE vault.cv_audit_log;
    RAISE EXCEPTION 'The audit log accepted a truncate';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE '%append-only%' THEN RAISE; END IF;
  END;
  BEGIN
    INSERT INTO vault.cv_audit_log (occurred_at, actor_role, action, purpose) VALUES (now(), 'visitor', 'check', 'x');
    RAISE EXCEPTION 'An unknown audit actor role was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  IF to_regclass('vault."__EFMigrationsHistory"') IS NULL
      OR EXISTS (SELECT 1 FROM "__EFMigrationsHistory" WHERE "MigrationId" LIKE '%CreatePiiVault') THEN
    RAISE EXCEPTION 'Vault migrations must be tracked in their own history table';
  END IF;
END $$;
SQL
run_sql postgres <<'SQL'
DO $$ BEGIN
  IF (SELECT count(*) FROM domains) <> 7 OR (SELECT count(*) FROM skills) <> 7 OR (SELECT count(*) FROM criteria) <> 21 THEN
    RAISE EXCEPTION 'Incorrect catalogue seed counts';
  END IF;
  IF (SELECT count(*) FROM competency_groups) <> 14
      OR (SELECT count(*) FROM proficiency_levels) <> 4
      OR (SELECT count(*) FROM behavior_indicators) <> 126
      OR (SELECT count(*) FROM cv_rubric_rules) <> 56 THEN
    RAISE EXCEPTION 'Incorrect CV framework seed counts';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM proficiency_levels WHERE "Ordinal" = 0 AND "Code" = 'NO_EVIDENCE')
      OR (SELECT count(*) FROM competency_framework_versions WHERE "IsActive") <> 1
      OR NOT EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v1' AND "Status" = 'Published' AND "IsActive")
      OR NOT EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v1' AND "Source" LIKE '%Expert review and approval were confirmed%')
      OR NOT EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v1-draft' AND "Status" = 'Draft' AND NOT "IsActive") THEN
    RAISE EXCEPTION 'Level zero or CV publication state is incorrect';
  END IF;
  BEGIN
    UPDATE competency_framework_versions SET "IsActive" = true WHERE "Version" = 'cv-v1-draft';
    RAISE EXCEPTION 'Draft framework was allowed to become active';
  EXCEPTION WHEN check_violation THEN NULL; END;
  IF (SELECT nextval(pg_get_serial_sequence('competency_framework_versions', 'Id'))) <= 2
      OR (SELECT nextval(pg_get_serial_sequence('behavior_indicators', 'Id'))) <= 126
      OR (SELECT nextval(pg_get_serial_sequence('cv_rubric_rules', 'Id'))) <= 56 THEN
    RAISE EXCEPTION 'CV seed identity sequences were not advanced';
  END IF;
  BEGIN
    UPDATE proficiency_levels SET "Code" = 'BASIC' WHERE "Ordinal" = 0;
    RAISE EXCEPTION 'Incorrect level code was accepted';
  EXCEPTION WHEN check_violation OR unique_violation THEN NULL; END;
  BEGIN
    UPDATE behavior_indicators SET "Level" = 0 WHERE "Id" = 1;
    RAISE EXCEPTION 'A no-evidence behavior indicator was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    UPDATE behavior_indicators SET "FrameworkVersionId" = 999 WHERE "Id" = 1;
    RAISE EXCEPTION 'Cross-version indicator reference was accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status)
    VALUES ('mcq_single', 'missing taxonomy', '{}', 'Published');
    RAISE EXCEPTION 'Published question without classification was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status, group_code, target_level)
    VALUES ('mcq_single', 'invalid taxonomy', '{}', 'Published', 'TOOLS', 0);
    RAISE EXCEPTION 'Invalid target level was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status, skill_id) VALUES ('mcq_single', 'invalid', '{}', 'Draft', 999);
    RAISE EXCEPTION 'Question skill foreign key did not reject an invalid ID';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status, difficulty_level) VALUES ('mcq_single', 'invalid', '{}', 'Draft', 10);
    RAISE EXCEPTION 'Difficulty constraint did not reject 10';
  EXCEPTION WHEN check_violation THEN NULL; END;
  IF NOT EXISTS (SELECT 1 FROM test_level_mappings WHERE version = 'tl-v1-draft' AND status = 'Draft' AND NOT is_active
      AND intermediate_min_percent = 50 AND advanced_min_percent = 80 AND min_items_per_group = 5)
      OR NOT EXISTS (SELECT 1 FROM test_level_mappings WHERE version = 'tl-v1' AND status = 'Published' AND is_active
      AND intermediate_min_percent = 50 AND advanced_min_percent = 80 AND min_items_per_group = 5
      AND review_notes LIKE '%confirmed expert approval%')
      OR (SELECT count(*) FROM test_level_mappings WHERE is_active) <> 1
      OR (SELECT nextval(pg_get_serial_sequence('test_level_mappings', 'id'))) <= 2 THEN
    RAISE EXCEPTION 'Level mapping seeds, the active rule or the sequence are incorrect';
  END IF;
  BEGIN
    UPDATE test_level_mappings SET is_active = true WHERE version = 'tl-v1-draft';
    RAISE EXCEPTION 'Draft level mapping was allowed to become active';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    UPDATE test_level_mappings SET advanced_min_percent = 40 WHERE version = 'tl-v1-draft';
    RAISE EXCEPTION 'Inverted level thresholds were accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status, group_code, target_level)
    VALUES ('mcq_single', 'unreviewed', '{}', 'Reviewed', 'DATA', 1);
    RAISE EXCEPTION 'Reviewed status without a review record was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO questions (type, content, metadata, status, reviewed_by) VALUES ('mcq_single', 'half review', '{}', 'Draft', 'x');
    RAISE EXCEPTION 'Reviewer without review time was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO exams (title, description, duration_minutes, pass_score, question_count, status, created_at, updated_at, is_standard)
    VALUES ('No blueprint', '', 60, 1, 0, 'draft', now(), now(), true);
    RAISE EXCEPTION 'Standard exam without a blueprint was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO exams (title, description, duration_minutes, pass_score, question_count, status, created_at, updated_at, is_standard, blueprint)
    VALUES ('Standard A', '', 60, 1, 0, 'active', now(), now(), true, '{}'), ('Standard B', '', 60, 1, 0, 'active', now(), now(), true, '{}');
    RAISE EXCEPTION 'Two active standard exams were accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    WITH exam AS (INSERT INTO exams (title, description, duration_minutes, pass_score, question_count, status, created_at, updated_at)
                  VALUES ('Scores', '', 60, 1, 0, 'active', now(), now()) RETURNING exam_id),
         session AS (INSERT INTO test_sessions (session_id, user_id, exam_id, start_time, total_score, status)
                     SELECT gen_random_uuid(), 'u', exam_id, now(), 0, 'Completed' FROM exam RETURNING session_id)
    INSERT INTO test_group_scores (session_id, group_code, raw_score, max_score, item_count, percent, level, computed_at)
    SELECT session_id, 'DATA', 4, 5, 5, 80, 3, now() FROM session;
    RAISE EXCEPTION 'A group level without its mapping version was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
END $$;
CREATE DATABASE legacy;
CREATE DATABASE duplicate_exam_questions;
CREATE DATABASE active_level_mapping;
CREATE DATABASE existing_cv;
CREATE DATABASE custom_mappings;
CREATE DATABASE unresolved_published;
SQL
run_sql legacy < "$validation_dir/baseline.sql"
run_sql legacy <<'SQL'
INSERT INTO questions (type, content, metadata, status, difficulty_level)
VALUES ('mcq_single', 'recognized group', '{"group":"AITools","level":"Advanced"}', 'Published', 10),
       ('mcq_single', 'unknown group', '{"group":"ambiguous old group"}', 'Draft', 2);
SQL
run_sql legacy < "$validation_dir/catalog.sql"
run_sql legacy < "$validation_dir/taxonomy.sql"
run_sql legacy <<'SQL'
UPDATE cv_rubric_rules SET "Example" = 'Expert edit retained' WHERE "Id" = 2;
SQL
run_sql legacy < "$validation_dir/rubric.sql"
run_sql legacy < "$validation_dir/release.sql"
run_sql legacy < "$validation_dir/review.sql"
run_sql legacy <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM cv_rubric_rules WHERE "Id" = 2 AND "Example" = 'Expert edit retained')
    OR NOT EXISTS (SELECT 1 FROM cv_rubric_rules WHERE "Id" = 3 AND "AcceptedEvidence" LIKE '%vận dụng độc lập%') THEN
    RAISE EXCEPTION 'Thesis rubric migration overwrote an edited draft or missed seed rows';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM cv_rubric_rules WHERE "FrameworkVersionId" = 2 AND "GroupCode" = 'FOUNDATION' AND "Level" = 1 AND "AcceptedEvidence" LIKE '%học phần/chứng chỉ có sản phẩm%')
    OR NOT EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v1' AND "IsActive" AND "Source" LIKE '%Expert review and approval were confirmed%') THEN
    RAISE EXCEPTION 'Published CV framework was not seeded independently of the edited draft';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM questions WHERE content = 'recognized group' AND skill_id = 6 AND difficulty_level IS NULL
    AND metadata->>'legacyDifficultyLevel' = '10' AND metadata->>'level' = 'Advanced'
    AND group_code = 'TOOLS' AND target_level = 3 AND metadata->>'legacyGroup' = 'AITools') THEN
    RAISE EXCEPTION 'Legacy backfill or difficulty preservation failed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM questions WHERE content = 'unknown group' AND skill_id IS NULL AND difficulty_level = 2 AND group_code IS NULL) THEN
    RAISE EXCEPTION 'Ambiguous group was modified';
  END IF;
END $$;
INSERT INTO exams (title, description, duration_minutes, pass_score, question_count, status, created_at, updated_at)
VALUES ('Standard Test', 'Dynamically generated standard assessment.', 60, 1, 1, 'active', now(), now()),
       ('Hand-built exam', 'Kept active', 30, 1, 1, 'active', now(), now());
INSERT INTO test_sessions (session_id, user_id, exam_id, start_time, total_score, status)
SELECT gen_random_uuid(), 'legacy-user', exam_id, now(), 1, 'Completed' FROM exams WHERE title = 'Standard Test';
SQL
run_sql legacy < "$validation_dir/testbranch.sql"
run_sql legacy <<'SQL'
DO $$ BEGIN
  IF (SELECT status FROM exams WHERE title = 'Standard Test') <> 'archived'
      OR (SELECT status FROM exams WHERE title = 'Hand-built exam') <> 'active'
      OR NOT EXISTS (SELECT 1 FROM test_sessions WHERE user_id = 'legacy-user')
      OR NOT EXISTS (SELECT 1 FROM questions WHERE content = 'recognized group' AND status = 'Published' AND reviewed_at IS NULL) THEN
    RAISE EXCEPTION 'Phase 2 migration changed legacy exams, sessions or questions incorrectly';
  END IF;
END $$;
INSERT INTO test_group_scores (session_id, group_code, raw_score, max_score, item_count, percent, computed_at)
SELECT session_id, g.code, g.raw, 5, g.items, g.pct, now()
FROM test_sessions, (VALUES ('DATA', 4, 5, 80), ('ETHICS', 2, 5, 40), ('TOOLS', 3, 3, 100)) AS g(code, raw, items, pct)
WHERE user_id = 'legacy-user';
SQL
run_sql legacy < "$validation_dir/levels.sql"
run_sql legacy <<'SQL'
DO $$ BEGIN
  IF (SELECT level FROM test_group_scores WHERE group_code = 'DATA') <> 3
      OR (SELECT level FROM test_group_scores WHERE group_code = 'ETHICS') <> 1
      OR (SELECT level FROM test_group_scores WHERE group_code = 'TOOLS') IS NOT NULL
      OR EXISTS (SELECT 1 FROM test_group_scores WHERE level_mapping_version IS DISTINCT FROM 'tl-v1') THEN
    RAISE EXCEPTION 'tl-v1 release did not backfill unmapped group scores correctly';
  END IF;
END $$;
SQL
run_sql legacy < "$validation_dir/cvintake.sql"
run_sql legacy < "$validation_dir/vault.sql"
run_sql legacy <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM cv_consent_forms WHERE version = 'consent-v1-draft')
      OR to_regclass('vault.cv_audit_log') IS NULL
      OR (SELECT count(*) FROM test_group_scores) <> 3 THEN
    RAISE EXCEPTION 'Phase 3 migrations did not upgrade a Phase 2 database cleanly';
  END IF;
END $$;
SQL
run_sql legacy <<'SQL'
INSERT INTO cv_documents (id, pseudo_id, source, is_synthetic, status, format, quality_flags, auto_inference_allowed, attempts, created_at)
VALUES ('00000000-0000-0000-0000-0000000000a1', gen_random_uuid(), 'A', false, 'Pending', 'pdf', '[]', false, 0, now());
SQL
run_sql legacy < "$validation_dir/annotation.sql"
run_sql legacy <<'SQL'
DO $$
DECLARE doc uuid := '00000000-0000-0000-0000-0000000000a1';
BEGIN
  IF (SELECT provenance FROM cv_documents WHERE id = doc) IS NOT NULL THEN
    RAISE EXCEPTION 'Phase 4 migration did not upgrade an existing CV row cleanly';
  END IF;
  BEGIN
    INSERT INTO cv_adjudications (document_id, group_code, level, spans, reason, adjudicator_id, guideline_version, framework_version, preprocessing_version, updated_at)
    VALUES (doc, 'DATA', 2, '[]', 'disagreement', 'u', 'g', 'cv-v1', 'pp', now());
    RAISE EXCEPTION 'A level 2 adjudication without evidence was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO cv_adjudications (document_id, group_code, level, spans, reason, adjudicator_id, guideline_version, framework_version, preprocessing_version, updated_at)
    VALUES (doc, 'LEADERSHIP', 0, '[]', 'disagreement', 'u', 'g', 'cv-v1', 'pp', now());
    RAISE EXCEPTION 'An adjudication for an unknown group was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    INSERT INTO cv_annotation_tasks (document_id, annotator, status, attempts, requested_at) VALUES (doc, 'C', 'Pending', 0, now());
    RAISE EXCEPTION 'A third LLM annotator was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  INSERT INTO cv_annotation_tasks (document_id, annotator, status, attempts, requested_at) VALUES (doc, 'A', 'Pending', 0, now());
  INSERT INTO cv_annotations (id, document_id, annotator_id, annotator_kind, model, prompt_version, temperature, guideline_version, framework_version, preprocessing_version, labels, created_at)
  VALUES (gen_random_uuid(), doc, 'llm:A', 'llm', 'm', 'rubric-v1', 0, 'g', 'cv-v1', 'pp', '[]', now());
  INSERT INTO cv_adjudications (document_id, group_code, level, spans, reason, adjudicator_id, guideline_version, framework_version, preprocessing_version, updated_at)
  VALUES (doc, 'DATA', 1, '[{"start":0,"end":4,"section":"SKILLS","indicator":"DATA.1.1"}]', 'disagreement', 'u', 'g', 'cv-v1', 'pp', now());
  INSERT INTO cv_review_requests (document_id, reason, requested_at) VALUES (doc, 'test_split', now());
  DELETE FROM cv_documents WHERE id = doc;
  IF (SELECT count(*) FROM cv_annotation_tasks) + (SELECT count(*) FROM cv_annotations)
      + (SELECT count(*) FROM cv_adjudications) + (SELECT count(*) FROM cv_review_requests) <> 0 THEN
    RAISE EXCEPTION 'Deleting a CV left annotation data behind';
  END IF;
END $$;
SQL
run_sql legacy <<'SQL'
INSERT INTO cv_documents (id, pseudo_id, source, is_synthetic, status, format, quality_flags, auto_inference_allowed, attempts, created_at)
VALUES ('00000000-0000-0000-0000-0000000000a2', gen_random_uuid(), 'A', false, 'Pending', 'pdf', '[]', false, 0, now());
SQL
run_sql legacy < "$validation_dir/predictions.sql"
run_sql legacy <<'SQL'
DO $$
DECLARE doc uuid := '00000000-0000-0000-0000-0000000000a2'; prediction uuid := gen_random_uuid();
BEGIN
  IF NOT EXISTS (SELECT 1 FROM cv_documents WHERE id = doc) THEN
    RAISE EXCEPTION 'Phase 8 migration did not keep an existing CV row';
  END IF;
  INSERT INTO cv_model_bundles (version, manifest_sha256, manifest, framework_version, preprocessing_version, dictionary_version, is_active, registered_at, activated_at)
  VALUES ('b1', 'h', '{}', 'cv-v1', 'pp', 'lex', true, now(), now());
  BEGIN
    INSERT INTO cv_model_bundles (version, manifest_sha256, manifest, framework_version, preprocessing_version, dictionary_version, is_active, registered_at, activated_at)
    VALUES ('b2', 'h', '{}', 'cv-v1', 'pp', 'lex', true, now(), now());
    RAISE EXCEPTION 'Two active model bundles were accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  INSERT INTO cv_predictions (id, cv_id, status, trigger, text_sha256, model_version, preprocessing_version, framework_version, fallback, needs_review, attempts, requested_at)
  VALUES (prediction, doc, 'Queued', 'upload', 'h', 'b1', 'pp', 'cv-v1', false, false, 0, now());
  BEGIN
    INSERT INTO cv_predictions (id, cv_id, status, trigger, text_sha256, model_version, preprocessing_version, framework_version, fallback, needs_review, attempts, requested_at)
    VALUES (gen_random_uuid(), doc, 'Processing', 'admin', 'h', 'b1', 'pp', 'cv-v1', false, false, 0, now());
    RAISE EXCEPTION 'Two unfinished predictions for one CV were accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    UPDATE cv_predictions SET status = 'Done' WHERE id = prediction;
    RAISE EXCEPTION 'A finished prediction without a result was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    UPDATE cv_predictions SET fallback = true WHERE id = prediction;
    RAISE EXCEPTION 'A fallback without its reason was accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  BEGIN
    DELETE FROM cv_model_bundles WHERE version = 'b1';
    RAISE EXCEPTION 'A model bundle with predictions was deleted';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  INSERT INTO cv_prediction_feedback (prediction_id, group_code, level, reviewer_id, updated_at) VALUES (prediction, 'DATA', 2, 'u', now());
  DELETE FROM cv_documents WHERE id = doc;
  IF (SELECT count(*) FROM cv_predictions) + (SELECT count(*) FROM cv_prediction_feedback) <> 0 THEN
    RAISE EXCEPTION 'Deleting a CV left predictions behind';
  END IF;
END $$;
SQL
for script in baseline catalog taxonomy rubric release review; do
  run_sql duplicate_exam_questions < "$validation_dir/$script.sql"
done
run_sql duplicate_exam_questions <<'SQL'
INSERT INTO questions (type, content, metadata, status) VALUES ('mcq_single', 'repeated', '{}', 'Draft');
INSERT INTO exams (title, description, duration_minutes, pass_score, question_count, status, created_at, updated_at)
VALUES ('Repeated', '', 60, 1, 2, 'active', now(), now());
INSERT INTO exam_questions (exam_id, question_id, order_index, point_value)
SELECT e.exam_id, q.question_id, n, 1 FROM exams e, questions q, generate_series(1, 2) n;
SQL
if docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d duplicate_exam_questions < "$validation_dir/testbranch.sql" > "$validation_dir/duplicate-guard.log" 2>&1; then
  echo 'Duplicate exam questions were incorrectly accepted.' >&2
  exit 1
fi
grep -q 'An exam lists the same question more than once' "$validation_dir/duplicate-guard.log"
run_sql duplicate_exam_questions <<'SQL'
DO $$ BEGIN
  IF to_regclass('test_group_scores') IS NOT NULL OR (SELECT count(*) FROM exam_questions) <> 2 THEN
    RAISE EXCEPTION 'Duplicate guard failed to preserve the pre-migration database';
  END IF;
END $$;
SQL
for script in baseline catalog taxonomy rubric release review testbranch; do
  run_sql active_level_mapping < "$validation_dir/$script.sql"
done
run_sql active_level_mapping <<'SQL'
UPDATE test_level_mappings SET status = 'Published', published_at = now(), reviewed_by = 'Earlier panel', is_active = true
WHERE version = 'tl-v1-draft';
SQL
if docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d active_level_mapping < "$validation_dir/levels.sql" > "$validation_dir/levels-guard.log" 2>&1; then
  echo 'An existing active level mapping was incorrectly replaced.' >&2
  exit 1
fi
grep -q 'tl-v1 release conflicts with existing level mappings' "$validation_dir/levels-guard.log"
run_sql active_level_mapping <<'SQL'
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM test_level_mappings WHERE version = 'tl-v1')
      OR NOT EXISTS (SELECT 1 FROM test_level_mappings WHERE version = 'tl-v1-draft' AND is_active) THEN
    RAISE EXCEPTION 'Level mapping guard modified the existing active rule';
  END IF;
END $$;
SQL
run_sql existing_cv < "$validation_dir/baseline.sql"
run_sql existing_cv < "$validation_dir/catalog.sql"
run_sql existing_cv < "$validation_dir/taxonomy.sql"
run_sql existing_cv < "$validation_dir/rubric.sql"
run_sql existing_cv <<'SQL'
INSERT INTO competency_framework_versions ("Id", "Version", "Status", "Source", "PublishedAt", "IsActive")
VALUES (2, 'cv-v2', 'Published', 'Existing reviewed release', '2026-10-11T00:00:00+00:00', true);
SQL
if docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d existing_cv < "$validation_dir/release.sql" > "$validation_dir/release-guard.log" 2>&1; then
  echo 'Existing active CV release was incorrectly replaced.' >&2
  exit 1
fi
grep -q 'CV v1 release conflicts with existing framework data' "$validation_dir/release-guard.log"
run_sql existing_cv <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v2' AND "IsActive")
      OR EXISTS (SELECT 1 FROM competency_framework_versions WHERE "Version" = 'cv-v1') THEN
    RAISE EXCEPTION 'CV release guard modified an existing active version';
  END IF;
END $$;
SQL
run_sql unresolved_published < "$validation_dir/baseline.sql"
run_sql unresolved_published < "$validation_dir/catalog.sql"
run_sql unresolved_published <<'SQL'
INSERT INTO questions (type, content, metadata, status)
VALUES ('mcq_single', 'needs review', '{"group":"unmapped group","level":"Basic"}', 'Published');
SQL
if docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d unresolved_published < "$validation_dir/taxonomy.sql" > "$validation_dir/taxonomy-guard.log" 2>&1; then
  echo 'Unresolved published question was incorrectly accepted.' >&2
  exit 1
fi
grep -q 'Published questions need group/level reconciliation' "$validation_dir/taxonomy-guard.log"
run_sql unresolved_published <<'SQL'
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'questions' AND column_name = 'group_code')
    OR (SELECT status FROM questions WHERE content = 'needs review') <> 'Published' THEN
    RAISE EXCEPTION 'Taxonomy guard failed to preserve the existing question';
  END IF;
END $$;
SQL
run_sql custom_mappings < "$validation_dir/baseline.sql"
run_sql custom_mappings <<'SQL'
INSERT INTO questions (type, content, metadata, status, skill_id) VALUES ('mcq_single', 'custom mapping', '{}', 'Draft', 99);
SQL
if docker exec -i "$container_name" psql -v ON_ERROR_STOP=1 -U postgres -d custom_mappings < "$validation_dir/catalog.sql" > "$validation_dir/guard.log" 2>&1; then
  echo 'Custom mappings were incorrectly accepted.' >&2
  exit 1
fi
grep -q 'Existing skill mappings require reconciliation' "$validation_dir/guard.log"
run_sql custom_mappings <<'SQL'
DO $$ BEGIN
  IF (SELECT skill_id FROM questions WHERE content = 'custom mapping') <> 99 OR to_regclass('frameworks') IS NOT NULL THEN
    RAISE EXCEPTION 'Guard failed to preserve the pre-migration database';
  END IF;
END $$;
SQL
echo 'PostgreSQL schema checks passed: fresh install, repeat apply, constraints, legacy backfill, test-branch migration, level rule release and backfill, CV intake and PII vault (constraints, append-only audit, upgrade from Phase 2), CV annotation (constraints, cascade deletion, upgrade from Phase 3), CV predictions (constraints, cascade deletion, upgrade from Phase 4), existing release and reconciliation guards.'
