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

# The repository's tags are immutable except the moving ones ($IMAGE_TAG and
# last-good). A re-run, or a manual deploy of an older commit, builds a new
# image whose commit tag already names the earlier build; that tag is only a
# label, so keep it and carry on. The candidate tag and the recorded digest
# say exactly which build went live. Until the next commit is deployed,
# recording-runtime.py and tutor_video_release.py (which look images up by
# the commit tag) see the earlier build and report a digest mismatch.
tag_commit() { # manifest-json
  local out
  if ! out=$(aws ecr put-image --repository-name "$ECR_REPOSITORY" --image-tag "$COMMIT" \
               --image-manifest "$1" 2>&1); then
    if grep -q ImageAlreadyExistsException <<<"$out"; then
      return 0
    elif grep -q ImageTagAlreadyExistsException <<<"$out"; then
      echo "::warning::ECR tag $COMMIT already names an earlier build of this commit and can't be moved (immutable tags); the candidate tag records this build; recording and tutor-video checks will report a digest mismatch until the next commit is deployed"
      return 0
    fi
    echo "$out" >&2
    return 1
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
  local failed i
  local -a all_services batch
  mapfile -t all_services < <(services)
  [ "${#all_services[@]}" -gt 0 ] || { echo '::error::No ECS services found'; return 1; }
  # ECS accepts at most 10 services per wait or describe request.
  for ((i = 0; i < ${#all_services[@]}; i += 10)); do
    batch=("${all_services[@]:i:10}")
    # The waiter checks every 15 s for 10 min; allow two rounds per batch.
    aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services "${batch[@]}" \
      || aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services "${batch[@]}" || return 1
    aws ecs describe-services --cluster "$ECS_CLUSTER" --services "${batch[@]}" \
      --query 'services[].[serviceName,runningCount,deployments[0].rolloutState]' --output table || return 1
    failed=$(aws ecs describe-services --cluster "$ECS_CLUSTER" --services "${batch[@]}" \
      --query "services[?deployments[0].rolloutState=='FAILED'].serviceName" --output text) || return 1
    [ -z "$failed" ] || { echo "::error::Rollout failed for: $failed"; return 1; }
  done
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
    tag_commit "$manifest"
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
    # /health/ is the private ALB liveness path; the public CDN may serve
    # React's index.html there with HTTP 200. Verify Django and DB readiness.
    "$PYTHON" .github/ci/backend_health_smoke.py "$SITE_URL" || fail=1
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

  resilience)
    # Resiliency check (improvement plan V2 H6): stop one running task of the
    # API service with the most tasks and check that ECS replaces it and the
    # replacement passes the load balancer's health checks. This proves the
    # new release survives losing a task. Skipped when no API service runs 2
    # or more tasks (stopping the only task would be an outage), or with
    # RESILIENCE_CHECK=off. A failure fails the deploy, so it rolls back.
    [ "${RESILIENCE_CHECK:-on}" != off ] || { echo 'Resiliency check: off'; exit 0; }
    target=""; most=1
    for s in $(services); do
      case "$s" in *-api) ;; *) continue ;; esac   # web services only
      read -r running desired < <(aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$s" \
        --query 'services[0].[runningCount,desiredCount]' --output text) || true
      # Only a steady service: every task it should have is running
      if [ "${running:-0}" -gt "$most" ] && [ "$running" -ge "${desired:-0}" ]; then
        target=$s; most=$running
      fi
    done
    if [ -z "$target" ]; then
      echo 'Resiliency check: skipped, no API service runs 2 or more tasks'; exit 0
    fi
    stopped=$(aws ecs list-tasks --cluster "$ECS_CLUSTER" --service-name "$target" \
      --desired-status RUNNING --query 'taskArns[0]' --output text)
    [[ "$stopped" == arn:* ]] || { echo "::error::No running task found in $target"; exit 1; }
    groups=$(aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$target" \
      --query 'services[0].loadBalancers[].targetGroupArn' --output text)
    aws ecs stop-task --cluster "$ECS_CLUSTER" --task "$stopped" \
      --reason 'deploy resiliency check' --query 'task.taskArn' --output text >/dev/null
    echo "Resiliency check: stopped 1 of $most tasks of $target; waiting for its replacement"
    healthy_everywhere() { # task-ip -> 0 if healthy in every target group of the service
      local tg state
      for tg in $groups; do
        state=$(aws elbv2 describe-target-health --target-group-arn "$tg" \
          --query "TargetHealthDescriptions[?Target.Id=='$1'].TargetHealth.State | [0]" --output text)
        [ "$state" = healthy ] || return 1
      done
    }
    started=$SECONDS
    deadline=$((SECONDS + ${RESILIENCE_TIMEOUT:-420}))   # night-api holds traffic ~150 s after start
    while [ "$SECONDS" -lt "$deadline" ]; do
      sleep "${RESILIENCE_POLL:-15}"
      tasks=$(aws ecs list-tasks --cluster "$ECS_CLUSTER" --service-name "$target" \
        --desired-status RUNNING --query 'taskArns[]' --output text | tr '\t' ' ')
      case " $tasks " in *" $stopped "*) continue ;; esac   # not stopped yet
      read -r running desired < <(aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$target" \
        --query 'services[0].[runningCount,desiredCount]' --output text) || true
      [ -n "$tasks" ] && [ "${running:-0}" -ge "${desired:-1}" ] || continue
      ok=1
      while read -r arn status ip; do
        [ "$status" = RUNNING ] && healthy_everywhere "$ip" || { ok=0; break; }
      done < <(aws ecs describe-tasks --cluster "$ECS_CLUSTER" --tasks $tasks \
        --query 'tasks[].[taskArn,lastStatus,attachments[0].details[?name==`privateIPv4Address`].value|[0]]' \
        --output text)
      if [ "$ok" = 1 ]; then
        echo "Resiliency check: passed, $target is back to $running healthy tasks after $((SECONDS - started)) s"
        exit 0
      fi
    done
    echo "::error::Resiliency check: $target did not get back to its healthy task count in ${RESILIENCE_TIMEOUT:-420} s"
    exit 1
    ;;

  mark-good)
    tag_manifest last-good "$(manifest_of "$IMAGE_TAG")"
    echo "last-good = $COMMIT"
    ;;

  switch-release)
    # Rollback button (rollback-production.yml): make a stored release live.
    # rollback_release.py prepare has verified and downloaded it.
    digest=$(cat "$STATE/target-digest")
    [[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] && [ -s "$STATE/target-index.html" ] \
      || { echo '::error::No prepared rollback target' >&2; exit 1; }
    manifest=$(aws ecr batch-get-image --repository-name "$ECR_REPOSITORY" \
      --image-ids imageDigest="$digest" --query 'images[0].imageManifest' --output text)
    [ -n "$manifest" ] && [ "$manifest" != None ] || { echo '::error::Stored image missing' >&2; exit 1; }
    tag_manifest "$IMAGE_TAG" "$manifest"
    restart_all
    wait_stable
    # Old bundles are never deleted, so the older page keeps working
    aws s3 cp "$STATE/target-index.html" "s3://$BUCKET/index.html" \
      --content-type text/html --cache-control "no-cache" --only-show-errors
    invalidate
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
