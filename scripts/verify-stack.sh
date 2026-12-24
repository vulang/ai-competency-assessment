#!/usr/bin/env bash
set -euo pipefail
repo_root=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo_root"
validation_dir=$(mktemp -d)
project_name="ai-cas-phase0-check-$$"
cat > "$validation_dir/override.yml" <<'YAML'
services:
  postgres:
    ports: !override ["127.0.0.1::5432"]
  api:
    build:
      args:
        SDK_IMAGE: ${VALIDATION_SDK_IMAGE:-mcr.microsoft.com/dotnet/sdk:8.0}
    ports: !override ["127.0.0.1::8080"]
  frontend:
    ports: !override ["127.0.0.1::80"]
  ml-service:
    ports: !override ["127.0.0.1::8001"]
  cv-analyzer:
    ports: !override ["127.0.0.1::8002"]
  question-generator:
    ports: !override ["127.0.0.1::8000"]
  mongo:
    ports: !reset []
  rabbitmq:
    ports: !reset []
  minio:
    ports: !reset []
  qdrant:
    ports: !reset []
YAML
if [[ ${VALIDATION_TMPFS:-0} == 1 ]]; then
  cat > "$validation_dir/memory.yml" <<'YAML'
services:
  postgres:
    volumes: !reset []
    tmpfs: ["/var/lib/postgresql/data:size=256m"]
  rabbitmq:
    tmpfs: ["/var/lib/rabbitmq:size=512m,mode=1777"]
  mongo:
    volumes: !reset []
    tmpfs: ["/data/db:size=512m"]
  minio:
    volumes: !reset []
    tmpfs: ["/data:size=2g"]
  qdrant:
    volumes: !reset []
    tmpfs: ["/qdrant/storage:size=128m"]
  api:
    tmpfs: ["/home/app:size=64m,mode=1777", "/tmp:size=64m,mode=1777"]
YAML
fi
compose=(docker compose --project-name "$project_name" --project-directory "$repo_root/infra" -f "$repo_root/infra/docker-compose.yml" -f "$validation_dir/override.yml")
if [[ ${VALIDATION_TMPFS:-0} == 1 ]]; then compose+=(-f "$validation_dir/memory.yml"); fi
cleanup() {
  "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$validation_dir"
}
trap cleanup EXIT
# Force synthetic local settings; provider calls are not part of this smoke test.
export POSTGRES_DB=ai_competency POSTGRES_USER=postgres POSTGRES_PASSWORD=postgres
export AUTHENTICATION_ISSUER=http://localhost:5080/ OPENAI_API_KEY= CV_TIER3_API_KEY=
export CV_LLM_API_KEY= CV_LLM_MODEL= CV_ANNOTATOR_A_MODEL= CV_ANNOTATOR_B_MODEL= CV_ANNOTATOR_B_BASE_URL= CV_ANNOTATOR_B_API_KEY=
build_option=--build
if [[ ${VALIDATION_REUSE_IMAGES:-0} == 1 ]]; then build_option=--no-build; fi
if ! "${compose[@]}" up "$build_option" --detach --wait --wait-timeout 240; then
  "${compose[@]}" logs --no-color --tail 60
  exit 1
fi
api_address=$("${compose[@]}" port api 8080)
ui_address=$("${compose[@]}" port frontend 80)
ml_address=$("${compose[@]}" port ml-service 8001)
generator_address=$("${compose[@]}" port question-generator 8000)
cv_address=$("${compose[@]}" port cv-analyzer 8002)
# Phase 8: package a synthetic bundle with the analyzer's own libraries and publish it to MinIO.
"${compose[@]}" cp scripts/smoke-bundle.py cv-analyzer:/tmp/smoke-bundle.py
"${compose[@]}" cp data/dictionary/cv-lexicon-v1.yaml cv-analyzer:/tmp/lexicon.yaml
"${compose[@]}" cp data/frameworks/cv-v1.yaml cv-analyzer:/tmp/framework.yaml
"${compose[@]}" exec -T cv-analyzer sh -c 'python /tmp/smoke-bundle.py /tmp/lexicon.yaml /tmp/framework.yaml /tmp/cv-bundle-smoke && python -m cv_analyzer.serving.publish /tmp/cv-bundle-smoke'
python3 scripts/smoke-stack.py --api "http://$api_address" --ui "http://$ui_address" --ml "http://$ml_address" \
  --generator "http://$generator_address" --cv "http://$cv_address" --pii-out "$validation_dir/cv-pii.txt"

# Phase 3 (thesis §2.4.3): identifying values of the uploaded CVs exist only in the vault schema and
# the cv-raw bucket, never in analysis tables or service logs.
values=$(python3 -c 'import sys; print(",".join("$$" + v.strip() + "$$" for v in open(sys.argv[1], encoding="utf-8") if v.strip()))' "$validation_dir/cv-pii.txt")
"${compose[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d ai_competency -q <<SQL
CREATE FUNCTION pg_temp.hits(target_schema text, needle text) RETURNS bigint LANGUAGE plpgsql AS \$fn\$
DECLARE t text; n bigint; total bigint := 0;
BEGIN
  FOR t IN SELECT table_name FROM information_schema.tables WHERE table_schema = target_schema AND table_type = 'BASE TABLE' LOOP
    EXECUTE format('SELECT count(*) FROM %I.%I x WHERE x::text ILIKE %L', target_schema, t, '%' || needle || '%') INTO n;
    total := total + n;
  END LOOP;
  RETURN total;
END \$fn\$;
DO \$check\$
DECLARE v text;
BEGIN
  FOREACH v IN ARRAY ARRAY[$values] LOOP
    IF pg_temp.hits('public', v) > 0 THEN RAISE EXCEPTION 'CV PII found outside the vault: %', v; END IF;
    IF pg_temp.hits('vault', v) = 0 THEN RAISE EXCEPTION 'CV PII missing from the vault: %', v; END IF;
  END LOOP;
END \$check\$;
SQL
objects=$("${compose[@]}" exec -T minio sh -c 'find /data/cv-raw -name xl.meta | wc -l' | tr -d '[:space:]')
[[ $objects == 2 ]] || { echo "Expected 2 original CVs in cv-raw, found $objects" >&2; exit 1; }
"${compose[@]}" logs --no-color api cv-analyzer > "$validation_dir/service.log"
while IFS= read -r value; do
  if [[ -n $value ]] && grep -qiF -- "$value" "$validation_dir/service.log"; then
    echo "CV PII found in service logs: $value" >&2
    exit 1
  fi
done < "$validation_dir/cv-pii.txt"
echo 'CV storage checks passed: PII only in the vault schema and cv-raw bucket, none in analysis tables or logs.'
