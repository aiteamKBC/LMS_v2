#!/usr/bin/env bash
# Deploy steps for .github/workflows/deploy-aws.yml (one sub-command per step).
# Env from the workflow: AWS_REGION ECR_REPOSITORY ECS_CLUSTER IMAGE_TAG BUCKET
# DISTRIBUTION SITE_URL ALB_METRIC_ID COMMIT, and REGISTRY for "push-candidate".
#
# Exact rollback: the image that last passed a full deploy (health, smoke test
# and the post-deploy watch) carries the ECR tag "last-good". A failed deploy
# re-points the running tag ($IMAGE_TAG, what the task definitions use) at
# that exact manifest and restarts the services, and restores the index.html
# that was live before.
set -euo pipefail

STATE=.deploy-state
mkdir -p "$STATE"
PYTHON="${PYTHON:-python3}"

manifest_of() { # tag -> manifest JSON (empty if the tag doesn't exist)
  aws ecr batch-get-image --repository-name "$ECR_REPOSITORY" --image-ids imageTag="$1" \
    --query 'images[0].imageManifest' --output text 2>/dev/null | grep -v '^None$' || true
}

tag_manifest() { # tag manifest-json; no error if the tag already points there
  local out
  if ! out=$(aws ecr put-image --repository-name "$ECR_REPOSITORY" --image-tag "$1" \
               --image-manifest "$2" 2>&1); then
    grep -q ImageAlreadyExistsException <<<"$out" || { echo "$out" >&2; return 1; }
  fi
}

services() {
  if [ ! -s "$STATE/services" ]; then
    aws ecs list-services --cluster "$ECS_CLUSTER" --query 'serviceArns[]' --output text \
      | tr '\t' '\n' | sed 's#.*/##' | sort > "$STATE/services"
  fi
  cat "$STATE/services"
}

restart_all() {
  local names failed=0
  names=$(services) || return 1
  [ -n "$names" ] || { echo 'No deployment services resolved' >&2; return 1; }
  for s in $names; do
    aws ecs update-service --cluster "$ECS_CLUSTER" --service "$s" \
      --force-new-deployment --query 'service.serviceName' --output text || failed=1
  done
  return "$failed"
}

wait_stable() {
  # The waiter checks every 15 s for 10 min; allow two rounds
  aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services $(services) \
    || aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services $(services) || return 1
  aws ecs describe-services --cluster "$ECS_CLUSTER" --services $(services) \
    --query 'services[].[serviceName,runningCount,deployments[0].rolloutState]' --output table || return 1
  local failed
  failed=$(aws ecs describe-services --cluster "$ECS_CLUSTER" --services $(services) \
    --query "services[?deployments[0].rolloutState=='FAILED'].serviceName" --output text) || return 1
  [ -z "$failed" ] || { echo "::error::Rollout failed for: $failed"; return 1; }
}

invalidate() {
  local id
  id=$(aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION" \
         --paths '/*' --query Invalidation.Id --output text) || return 1
  aws cloudfront wait invalidation-completed --distribution-id "$DISTRIBUTION" --id "$id"
}

metric() { # name stat -> one value for the window
  aws cloudwatch get-metric-data --start-time "$WSTART" --end-time "$WEND" \
    --metric-data-queries "[{\"Id\":\"m\",\"MetricStat\":{\"Metric\":{\"Namespace\":\"AWS/ApplicationELB\",\"MetricName\":\"$1\",\"Dimensions\":[{\"Name\":\"LoadBalancer\",\"Value\":\"$ALB_METRIC_ID\"}]},\"Period\":120,\"Stat\":\"$2\"}}]" \
    --query 'MetricDataResults[0].Values[0]' --output text | sed 's/^None$/0/'
}

case "${1:?sub-command}" in
  push-candidate)
    [[ "$COMMIT" =~ ^[a-f0-9]{40}$ ]] || { echo 'Invalid release commit' >&2; exit 1; }
    REPO="$REGISTRY/$ECR_REPOSITORY"
    candidate="candidate-$COMMIT-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
    gunzip -c image.tar.gz | docker load
    # Only a unique candidate tag is pushed. Scheduled/replacement service tasks
    # keep pulling the live tag until the schema gate has succeeded.
    docker tag lms-backend:ci "$REPO:$candidate"
    docker push -q "$REPO:$candidate"
    "$PYTHON" .github/ci/calendar_release.py record --repository-uri "$REPO" --tag "$candidate"
    ;;

  promote)
    digest=$("$PYTHON" .github/ci/calendar_release.py verified-digest)
    manifest=$(aws ecr batch-get-image --repository-name "$ECR_REPOSITORY" \
      --image-ids imageDigest="$digest" --query 'images[0].imageManifest' --output text)
    [ -n "$manifest" ] && [ "$manifest" != None ] || { echo 'Candidate manifest missing' >&2; exit 1; }
    # Capture the previous live image before any live-tag mutation.
    current=$(manifest_of "$IMAGE_TAG")
    [ -n "$current" ] || { echo 'No previous image available for rollback' >&2; exit 1; }
    # Persist the exact pre-promotion image. Never overwrite this receipt on a
    # repeated attempt, and never resolve a mutable tag during rollback.
    ( set -o noclobber; printf '%s\n' "$current" > "$STATE/previous-image-manifest.json" )
    previous=$(manifest_of last-good)
    if [ -z "$previous" ]; then
      tag_manifest last-good "$current"
    elif [ "$previous" != "$current" ]; then
      echo 'Live image differs from last-good; reconcile the matching release before promotion' >&2
      exit 1
    fi
    tag_manifest "$COMMIT" "$manifest"
    # Record intent before the network write: an ambiguous put-image failure
    # must still trigger rollback. Additive database fields are retained.
    echo "pushed" > "$STATE/pushed"
    tag_manifest "$IMAGE_TAG" "$manifest"
    ;;

  roll)
    [ -f "$STATE/pushed" ] || { echo 'Image has not passed promotion' >&2; exit 1; }
    restart_all
    ;;

  wait)
    wait_stable
    ;;

  frontend)
    # Capture the complete static release, including non-hashed public assets.
    # A failed/incomplete backup must stop before any live mutation. The bucket
    # must be the dedicated frontend bucket and runner capacity verified by ops.
    aws s3 sync "s3://$BUCKET" "$STATE/previous-frontend" --only-show-errors
    [ -s "$STATE/previous-frontend/index.html" ] || { echo 'Frontend rollback backup missing' >&2; exit 1; }
    [ -s out/index.html ] || { echo 'Frontend candidate entry point missing' >&2; exit 1; }
    # Mark intent BEFORE the first upload: a partially failed sync needs rollback.
    echo "upload-started" > "$STATE/frontend"
    aws s3 sync out "s3://$BUCKET" --only-show-errors \
      --exclude "*.html" --cache-control "public,max-age=31536000,immutable"
    aws s3 sync out "s3://$BUCKET" --only-show-errors \
      --exclude "*" --include "*.html" --cache-control "no-cache"
    invalidate
    ;;

  smoke)
    fail=0
    check() { # path allowed-status-regex
      local code
      code=$(curl -s -o /dev/null -m 20 -w '%{http_code}' "$SITE_URL$1" || echo 000)
      echo "$1 -> $code"
      [[ "$code" =~ $2 ]] || { echo "::error::$1 returned $code"; fail=1; }
    }
    check "/" '^200$'
    check "/health/" '^200$'
    check "/learner/home" '^200$'             # React route (CloudFront function)
    check "/login_api/me/" '^(200|401|403)$'  # Django answers, not a 5xx
    check "/learner_api/" '^(200|401|403|404)$'
    check "/coach_api/qms/deep-dive/records/summary/" '^(401|403)$' # Staff-only QMS must reach Django, not SPA HTML
    exit $fail
    ;;

  watch)
    # Every minute for WATCH_MINUTES (default 5), look at the last 2 complete
    # minutes on the load balancer. Two bad checks in a row fail the deploy:
    #   5xx >= 10 and > 5% of requests, or average response time > 3 s
    bad=0
    for i in $(seq 1 "${WATCH_MINUTES:-5}"); do
      sleep 60
      WEND=$(date -u -d '-1 min' +%Y-%m-%dT%H:%M:00Z)
      WSTART=$(date -u -d '-3 min' +%Y-%m-%dT%H:%M:00Z)
      req=$(metric RequestCount Sum)
      t5=$(metric HTTPCode_Target_5XX_Count Sum)
      e5=$(metric HTTPCode_ELB_5XX_Count Sum)
      rt=$(metric TargetResponseTime Average)
      verdict=$(python3 - "$req" "$t5" "$e5" "$rt" <<'PY'
import sys
req, t5, e5, rt = (float(x or 0) for x in sys.argv[1:])
errors = t5 + e5
bad = (errors >= 10 and errors > 0.05 * max(req, 1)) or rt > 3.0
print(f"{'BAD' if bad else 'ok'} requests={req:.0f} 5xx={errors:.0f} avg_response={rt:.2f}s")
PY
)
      echo "minute $i: $verdict"
      if [[ "$verdict" == BAD* ]]; then bad=$((bad + 1)); else bad=0; fi
      if [ "$bad" -ge 2 ]; then
        echo "::error::Errors or response time stayed high after the deploy"
        exit 1
      fi
    done
    ;;

  mark-good)
    tag_manifest last-good "$(manifest_of "$IMAGE_TAG")"
    echo "last-good = $COMMIT"
    ;;

  rollback)
    rollback_failed=0
    if [ -f "$STATE/pushed" ]; then
      if [ ! -s "$STATE/previous-image-manifest.json" ]; then
        echo "::error::Captured previous image missing; manual recovery required"; rollback_failed=1
      elif good=$(cat "$STATE/previous-image-manifest.json") \
        && tag_manifest "$IMAGE_TAG" "$good" && restart_all && wait_stable; then
        echo "::warning::Backend and service workers rolled back to the captured previous image"
      else
        echo "::error::Backend/service rollback incomplete; manual recovery required"
        rollback_failed=1
      fi
    fi
    if [ -f "$STATE/frontend" ]; then
      if [ ! -s "$STATE/previous-frontend/index.html" ]; then
        echo 'Frontend rollback backup missing' >&2; rollback_failed=1
      # Force-copy assets before HTML, even when size matches a newer object.
      # Retain new unused assets; never delete remote objects during recovery.
      elif aws s3 cp "$STATE/previous-frontend" "s3://$BUCKET" --recursive --only-show-errors \
          --exclude "*.html" --cache-control "public,max-age=31536000,immutable" \
        && aws s3 cp "$STATE/previous-frontend" "s3://$BUCKET" --recursive --only-show-errors \
          --exclude "*" --include "*.html" --cache-control "no-cache" \
        && invalidate; then
        echo "::warning::Complete frontend release restored to the previous version"
      else
        echo "::error::Frontend rollback incomplete; manual recovery required"
        rollback_failed=1
      fi
    fi
    exit "$rollback_failed"
    ;;

  *)
    echo "unknown sub-command $1" >&2; exit 2
    ;;
esac
