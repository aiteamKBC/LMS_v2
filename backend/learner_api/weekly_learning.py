"""Read-only content/availability projection for Training and learning summaries.

Weekly HTTP routes use dashboard_weekly and coach_api.weekly_learning instead.
This helper retains the existing content/template readers used by other features.
"""
import re
from datetime import timezone



from .point_structure import point_projection
from .learning_plan import effective_training_plan, request_preset_cache
from .mappers import _s, flatten_training_plan, get_training_plan
from .models import _serialise_quiz_ref
from .retained_quiz_progress import retain_quiz_progress

# JavaScript's \s and String.prototype.trim() set. The availability rule below
# mirrors utils/learnerJourney.ts hasComponentContent, so it must strip exactly
# what the browser strips (Python's \s differs at \x1c-\x1f and \ufeff).
_JS_SPACE = ("\t\n\v\f\r \u00a0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
             + "\u2028\u2029\u202f\u205f\u3000\ufeff")
_SPACE_CLASS = f"[{re.escape(_JS_SPACE)}]"
_TAGS = re.compile(r"<[^>]*>")
_TEXT_NOISE = re.compile(rf"&nbsp;|{_SPACE_CLASS}")
_TOPIC_SPACE = re.compile(r"&nbsp;|&#160;", re.IGNORECASE)
_TYPE_SPACE = re.compile(rf"(?:{_SPACE_CLASS}|-)+")


def _js_trim(value):
    return value.strip(_JS_SPACE)


def _has_text(value):
    return isinstance(value, str) and bool(_TEXT_NOISE.sub("", _TAGS.sub("", value)))


def _has_url(value):
    return isinstance(value, str) and bool(_js_trim(value))


def _topic_has_content(topic):
    """lib/assignmentTopics.ts topicHasContent."""
    def html_text(value):
        return bool(_js_trim(_TOPIC_SPACE.sub(" ", _TAGS.sub("", value if isinstance(value, str) else ""))))
    resources = topic.get("resources") if isinstance(topic, dict) else None
    return isinstance(topic, dict) and (
        html_text(topic.get("question")) or html_text(topic.get("instructions")) or bool(resources))


def component_content_available(c):
    """Port of utils/learnerJourney.ts hasComponentContent.

    Kept in step by frontend/src/utils/__tests__/componentContentCases.json,
    which both this module's tests and the frontend's run.
    """
    ctype = c.get("type") if isinstance(c.get("type"), str) else ""
    ctype = _TYPE_SPACE.sub("_", _js_trim(ctype).lower())
    if ctype == "live_session":
        return (isinstance(c.get('liveSessionAccess'), dict) or _has_url(c.get('liveSessionUrl'))
                or _has_text(c.get('sessionDateTimeUtc')) or _has_text(c.get('sessionDate'))
                or bool(c.get('teamsLiveSessionId')) or _has_text(c.get('description')))
    if c.get("isQuiz"):
        meta = c.get("quizMeta") or {}
        questions = meta.get("questions")
        return meta.get("quizId") is not None and (questions if questions is not None else 0) > 0
    if ctype == "quiz":
        return False
    has_description = _has_text(c.get("description"))
    if ctype == "video":
        return (_has_url(c.get("videoUrl")) or bool(c.get("recordingSeriesId")
                and c.get("recordingSessionNumber") and c.get("recordingDate")))
    # A session recording linked to its live session plays that session's recording.
    if ctype == "recording_placeholder" and (c.get("recordingSeriesId")
            and c.get("recordingSessionNumber") and c.get("recordingDate")):
        return True
    if ctype in {"podcast", "audio"}:
        return _has_url(c.get("audioUrl")) or _has_url(c.get("resourceUrl")) or has_description
    if ctype == "reading":
        return (c.get("hasReadingContent") is True or _has_text(c.get("contentHtml"))
                or _has_url(c.get("resourceUrl")) or _has_url(c.get("audioUrl")) or has_description)
    if ctype in {"powerpoint", "presentation", "slides"}:
        return _has_url(c.get("resourceUrl")) or has_description
    if ctype == "reflection":
        return True
    if ctype == "assignment":
        return (any(_topic_has_content(topic) for topic in c.get("assignmentTopics") or [])
                or _has_text(c.get("assignmentBrief")) or _has_text(c.get("assignmentBriefHtml"))
                or _has_url(c.get("resourceUrl")) or _has_text(c.get("contentHtml"))
                or c.get("hasReadingContent") is True or has_description)
    return (_has_url(c.get("resourceUrl")) or _has_text(c.get("reflectionPrompt"))
            or _has_text(c.get("reflectionQuestion")) or _has_text(c.get("contentHtml"))
            or c.get("hasReadingContent") is True or _has_url(c.get("audioUrl"))
            or _has_text(c.get("assignmentBrief")) or _has_text(c.get("assignmentBriefHtml"))
            or has_description)


def _weekly_component(c):
    """Only what the Weekly panel renders, filters, links or counts."""
    meta = c.get("quizMeta")
    row = {
        "module": c.get("module"),
        "week": c.get("week"),
        "component": c.get("component"),
        "expectedOtjh": c.get("expectedOtjh"),
        "componentId": c.get("componentId"),
        **point_projection(c),
        **({"optionalVideo": True} if c.get("optionalVideo") is True else {}),
        "moduleId": c.get("moduleId"),
        "weekId": c.get("weekId"),
        "linkedSessionComponentId": c.get("linkedSessionComponentId"),
        "type": c.get("type"),
        "isQuiz": bool(c.get("isQuiz")),
        "quizMeta": {key: meta.get(key) for key in ("quizId", "questions", "duration", "timeUnit")}
        if isinstance(meta, dict) else None,
        "durationMinutes": c.get("durationMinutes"),
        # Codes drive the chips and KSB progress; descriptions are not shown here.
        "ksbMappings": [
            {"code": item.get("code"), "description": None,
             "classification": item.get("classification"), "weight": item.get("weight") or 0}
            for item in c.get("ksbMappings") or [] if isinstance(item, dict) and item.get("code")
        ],
        # The activity link picks its video route from the raw type and URL.
        "videoUrl": c.get("videoUrl"),
        # Replaces the descriptions, briefs and URLs the link rule reads.
        "contentAvailable": component_content_available(c),
    }
    ctype = c.get("type") if isinstance(c.get("type"), str) else ""
    if _TYPE_SPACE.sub("_", _js_trim(ctype).lower()) == "live_session":
        # The hero's "Next live session" link matches the scheduled lecture to
        # its authored activity by these dates (liveSessionRoute.ts).
        row["sessionDate"] = c.get("sessionDate")
        row["sessionDateTimeUtc"] = c.get("sessionDateTimeUtc")
        row['liveSessionAccess'] = c.get('liveSessionAccess')
        if c.get("additionalMeeting") is True:
            row["additionalMeeting"] = True
    # As learner-detail's compact mode: omitted means null to every consumer.
    return {key: value for key, value in row.items()
            if value is not None or key in {"module", "week", "component", "expectedOtjh"}}


def _progress(profile, *, active_only=False, include_activity_times=False):
    """The completion facts to_learner_detail splits from training_plan_progress."""
    if profile is None:
        return [], [], []
    entries = profile.progress_entries.filter(deleted_at__isnull=True) if active_only else profile.progress_entries
    rows = entries.exclude(kind="activity_event").values_list(
        "kind", "passed", "component_ref", "quiz_ref", "grade", "started_at", "submitted_at")
    quizzes, videos, components = [], {}, {}
    latest_saved = {}
    def save(bucket, key, item, started_at, submitted_at):
        if include_activity_times:
            # The compact completion projection used to drop non-quiz dates.
            # My Learning also needs the latest saved attempt as its resume anchor.
            at = max(((value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
                      for value in (started_at, submitted_at) if value is not None), default=0)
            if latest_saved.get(key, -1) > at:
                return
            latest_saved[key] = at
            item.update(startedAt=started_at.isoformat() if started_at else None,
                        submittedAt=submitted_at.isoformat() if submitted_at else '')
        bucket[key] = item
    for kind, passed, component_ref, quiz_ref, grade, started_at, submitted_at in rows:
        if kind == "quiz":
            # Every attempt: a failed one still marks the quiz "in progress".
            quizzes.append({
                "quizId": _serialise_quiz_ref(quiz_ref), "componentId": component_ref, "passed": passed,
                "grade": float(grade) if grade is not None else None,
                "startedAt": started_at.isoformat() if started_at else "",
                "submittedAt": submitted_at.isoformat() if submitted_at else "",
            })
        elif kind == "video":
            save(videos, (component_ref, passed), {"kind": kind, "componentId": component_ref, "passed": passed}, started_at, submitted_at)
        elif kind == "component" or (kind == "quiz_reading" and submitted_at):
            save(components, (kind, component_ref, passed), {"kind": kind, "componentId": component_ref, "passed": passed}, started_at, submitted_at)
    return quizzes, list(videos.values()), list(components.values())


def build_learning_content_summary(source, pk, *, learning_summary=False, assigned_modules=None, strict=False, week_ids=None, identities_only=False, progress=None, compact_content=False, preserve_legacy=False, include_component_details=False, resolved_metadata=None, schedule_metadata=False, monthly_content=False, selected_component_ids=None, standalone_quizzes=True, retained_quizzes=True, include_presentation=True):
    from learner_api.projection_performance import projection_stage

    # Same readers as build_learner_detail, without its write-on-read repairs.
    from .learner_detail import (_annotate_otjh, _append_week_quizzes,
                                 _apply_programme_assignment_template, _resolve_from_master)

    if not hasattr(source, '_canonical_training_plan'):
        from .identity import learner_profile_for_source
        from .learning_plan import install_canonical_training_plan_modules
        profile = learner_profile_for_source(source, pk, heal=False, fields=('id', 'enrolment_id'))
        if profile is None:
            source._canonical_training_plan = []
        else:
            install_canonical_training_plan_modules(source, profile)
    canonical_plan = (list(getattr(source, '_canonical_training_plan') or [])
                      if hasattr(source, '_canonical_training_plan') else None)
    if assigned_modules is None:
        assigned = canonical_plan if canonical_plan is not None else effective_training_plan(
            source, request_preset_cache(source))
    elif canonical_plan is not None:
        requested_ids = {
            str(entry.get('moduleId')) for entry in assigned_modules
            if isinstance(entry, dict) and entry.get('moduleId')
        }
        assigned = [
            entry for entry in canonical_plan
            if isinstance(entry, dict) and str(entry.get('moduleId') or '') in requested_ids
        ]
    else:
        assigned = assigned_modules
    if (identities_only and not preserve_legacy) or week_ids is not None:
        modules, weeks, components = [], [], []
    else:
        plan = get_training_plan(source)
        if identities_only and preserve_legacy and strict and resolved_metadata is not None:
            # This strict catalogue path rebuilds every id-bearing module from
            # master. Flatten only the id-less snapshots that survive that
            # replacement, rather than visiting every saved native component.
            plan = [entry for entry in plan if isinstance(entry, dict) and not entry.get('moduleId')]
        modules, weeks, components = flatten_training_plan(plan)
    # live_session_ids=False: the Teams series ids it looks up are never sent.
    # expected_otjh=True: master rows bring their expected hours, so only the
    # rest (legacy and snapshot-only entries) need _annotate_otjh's lookups.
    strict_options = {'strict': True} if strict else {}
    projection_options = {"week_ids": week_ids, "identities_only": identities_only} if identities_only or week_ids is not None else {}
    if compact_content:
        projection_options['compact_content'] = True
    if resolved_metadata is not None:
        projection_options['resolved_metadata'] = resolved_metadata
    if schedule_metadata:
        projection_options['schedule_metadata'] = True
    if monthly_content:
        projection_options['monthly_content'] = True
    if selected_component_ids is not None:
        projection_options['selected_component_ids'] = selected_component_ids
    if canonical_plan is not None:
        projection_options['plan_owned_only'] = True
    if identities_only and preserve_legacy:
        projection_options['catalogue_facts'] = True
    if not include_presentation:
        projection_options['include_presentation'] = False
    with projection_stage('native_content'):
        modules, weeks, components = _resolve_from_master(
            modules, weeks, components, assigned_modules=assigned, compact=True,
            live_session_ids=False, expected_otjh=not identities_only or preserve_legacy, **projection_options, **strict_options)
    if identities_only and preserve_legacy:
        # Certificate counts need the same Required flag as the activity viewer.
        # Master rows already carry it; only id-less snapshots need a lookup.
        _annotate_otjh([c for c in components if "expectedOtjh" not in c])
    if not identities_only:
        components = _apply_programme_assignment_template(components, getattr(source, "programme", ""))
        _annotate_otjh([c for c in components if "expectedOtjh" not in c])
    quiz_options = {"native_week_ids": True} if identities_only or week_ids is not None else {}
    if identities_only and preserve_legacy:
        quiz_options['catalogue_facts'] = True
    if resolved_metadata is not None and 'quiz_modules' in resolved_metadata:
        quiz_options['resolved_metadata'] = resolved_metadata
    if identities_only and preserve_legacy and not include_presentation:
        quiz_options['reuse_loaded_quizzes'] = True
    if standalone_quizzes:
        with projection_stage('native_quizzes'):
            weeks, components = _append_week_quizzes(weeks, components, assigned_modules=assigned, **strict_options, **quiz_options)
    owned_component_ids = None
    if canonical_plan is not None:
        from .learner_detail import _plan_owned_placements
        owned_component_ids = set(_plan_owned_placements(assigned)[0])
        components = [
            component for component in components
            if not component.get('moduleId') or _s(component.get('componentId')) in owned_component_ids
        ]

    # heal=False: this GET must never write, not even the identity self-heal.
    owned_profile = getattr(source, '_case_file_profile', None) if learning_summary or strict else None
    profile = owned_profile if owned_profile is not None else (learner_profile_for_source(source, pk, heal=False) if progress is None else None)
    with projection_stage('native_progress'):
        quiz_attempts, video_progress, component_progress = progress if progress is not None else _progress(
            profile, **({'active_only': True, 'include_activity_times': True} if preserve_legacy else {}))
    detail = {"components": components, "quizAttempts": quiz_attempts}
    # Compact projections need completed credit only, as learner-detail's summary.
    if progress is None and retained_quizzes:
        with projection_stage('retained_quizzes'):
            retain_quiz_progress(detail, completed_only=True, **strict_options)
        if owned_component_ids is not None:
            detail['retiredQuizComponents'] = [
                component for component in detail.get('retiredQuizComponents', [])
                if not component.get('moduleId') or _s(component.get('componentId')) in owned_component_ids
            ]
    if week_ids is not None:
        components = [c for c in components if str(c.get("weekId")) in set(map(str, week_ids))]
    # Catalogue identities (including retained legacy snapshots) feed counts,
    # dates and links only. Recording readiness belongs to material reads.
    if not identities_only:
        from .live_session_access import annotate_access
        components = annotate_access(source, components)
    result = {
        "id": str(source.id),
        # learnerHeaderPlan matches the learner's placement to choose the module.
        "programme": _s(source.programme),
        "cohort": _s(source.cohort),
        "group": _s(source.group),
        # buildLearnerJourney's module and week order, for the hero's lecture link.
        "modules": modules,
        "week": [{key: w.get(key) for key in ("module", "week", "moduleId", "weekId")} for w in weeks],
        "components": components if identities_only or include_component_details else [_weekly_component(c) for c in components],
        "quizAttempts": quiz_attempts,
        "videoProgress": video_progress,
        "componentProgress": component_progress,
    }
    if learning_summary:
        result['retiredQuizComponents'] = [_weekly_component(c) for c in detail.get('retiredQuizComponents', [])]
    return result
