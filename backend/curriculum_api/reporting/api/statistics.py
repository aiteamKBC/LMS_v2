"""Serve programme KSB statistics with the existing HTTP and cache contract."""
from curriculum_api.reporting.application.programme_statistics import KSB_STATS_UNAVAILABLE_MESSAGE, ProgrammeKsbStatsUnavailable


def curriculum_programme_ksb_stats(
    request,
    programme_id,
    *,
    CURRICULUM_LEARNER_DATA_TTL_SECONDS,
    build_programme_ksb_stats,
    cached_curriculum_value,
    clean_str,
    conditional_json_response,
    curriculum_visibility,
    encode_json_entry,
    encode_json_error_entry,
    forced_programme_ksb_design,
    request_bypasses_curriculum_cache,
):
    visibility = curriculum_visibility(request)
    identifier = clean_str(programme_id)
    force = request_bypasses_curriculum_cache(request)
    def build_entry():
        with forced_programme_ksb_design(force):
            stats = build_programme_ksb_stats(identifier, visibility)
        if not stats:
            return encode_json_error_entry('Programme not found.', status=404)
        if stats.get('ksbStatsUnavailable'):
            # Raised so the cache stores nothing; see programme_ksb_stats_batch.
            raise ProgrammeKsbStatsUnavailable('response', stats.get('ksbStatsError'))
        return encode_json_entry(stats)

    try:
        entry = cached_curriculum_value(
            f'programme-ksb-stats-response:{visibility}:{identifier}',
            build_entry,
            force=force,
            ttl=CURRICULUM_LEARNER_DATA_TTL_SECONDS,
            scope=identifier,
        )
    except ProgrammeKsbStatsUnavailable as failure:
        return conditional_json_response(request, encode_json_error_entry(
            failure.exc or KSB_STATS_UNAVAILABLE_MESSAGE, status=503,
        ))
    return conditional_json_response(request, entry)
