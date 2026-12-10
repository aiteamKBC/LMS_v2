import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { CurriculumProgramme, ProgrammeKsbStats } from '@/lib/curriculumApi';
import { fetchProgrammeKsbStatsBatch, PROGRAMME_KSB_STATS_BATCH_SIZE } from '@/api/programmeKsbStatsBatch';

/**
 * The KSB numbers a programme card shows, fetched per programme behind the list.
 *
 * They used to travel inside the list itself, and that is what made
 * `/curriculum/overview/`, `/curriculum/modules/` and `/curriculum/programmes/`
 * all take the same ~84s to answer on a cold cache: `ksbMapped` re-reads a
 * programme's whole authoring tree and the learner figures read its learners'
 * progress, so thirty programmes meant sixty extra reads before any of the three
 * could return — including for the Module Builder, which shows neither number.
 *
 * So the list answers first and the bars fill in. A card is readable without its
 * progress bar; it is not readable at all while the page is a skeleton.
 *
 * One request for all of them (split only past the server's cap). It used to be
 * one request per programme, but the curriculum client sends those one at a
 * time, so the last card waited for every card before it: ~60s in the browser
 * for eight cards whose numbers take ~8-11s to build. The server builds the
 * batch in one read scope and still caches each programme on its own, under the
 * key the single-programme endpoint uses.
 */
const REQUEST_TIMEOUT_MS = 120000;

const UNAVAILABLE_MESSAGE = 'The KSB figures could not be read just now. Retry to load them.';

/** One programme's KSB numbers, or why there are none. Absent while loading. */
export type ProgrammeKsbStatsEntry =
  | { state: 'ready'; stats: ProgrammeKsbStats }
  | { state: 'unavailable'; error: string };

export type ProgrammeKsbStatsView = {
  byId: Record<string, ProgrammeKsbStatsEntry>;
  /** Ask again for one programme whose numbers could not be read. */
  retry: (id: string) => void;
};

export function useProgrammeKsbStats(
  programmes: Pick<CurriculumProgramme, 'id' | 'sourceId'>[],
  options: { visibility?: 'all' | 'operational'; enabled?: boolean } = {},
): ProgrammeKsbStatsView {
  const { visibility, enabled = true } = options;
  const [byId, setById] = useState<Record<string, ProgrammeKsbStatsEntry>>({});
  // Bumped by retry() so the effect runs again for the ids it released.
  const [attempt, setAttempt] = useState(0);
  // Ids already requested in this mount, so a re-render with the same programmes
  // (or one more of them) does not re-fetch what is already on screen.
  const requestedRef = useRef<Set<string>>(new Set());

  const ids = programmes
    .map(programme => String(programme.sourceId || programme.id || '').trim())
    .filter(Boolean);
  // The dependency has to be the ids themselves, not the array identity: the
  // programmes array is rebuilt on every render of the page that owns it.
  const idKey = ids.join('|');

  const retry = useCallback((id: string) => {
    requestedRef.current.delete(id);
    // Back to loading, so the card stops showing the failure while it asks.
    setById(prev => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    setAttempt(value => value + 1);
  }, []);

  useEffect(() => {
    if (!enabled) return undefined;
    const requested = requestedRef.current;
    const wanted = idKey.split('|').filter(id => id && !requested.has(id));
    if (!wanted.length) return undefined;
    wanted.forEach(id => requested.add(id));

    const controller = new AbortController();
    // A cold build against the remote database can be slow; keep a finite limit.
    const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    let cancelled = false;
    const delivered = new Set<string>();

    const runBatch = async (batch: string[]): Promise<void> => {
      try {
        const result = await fetchProgrammeKsbStatsBatch(batch, controller.signal, { visibility });
        if (cancelled) return;
        const arrived: Record<string, ProgrammeKsbStatsEntry> = {};
        batch.forEach(id => {
          const value = result.stats[id];
          const error = result.errors[id];
          if (value) arrived[id] = { state: 'ready', stats: value };
          else if (error) arrived[id] = { state: 'unavailable', error };
          else arrived[id] = { state: 'unavailable', error: 'This programme’s KSB figures were not found.' };
          // Only real numbers stay requested; a failure may be asked for again.
          if (!value) requested.delete(id);
        });
        Object.keys(arrived).forEach(id => delivered.add(id));
        setById(prev => ({ ...prev, ...arrived }));
      } catch (reason) {
        // A cancelled run already released its ids in the cleanup below, and a
        // newer run may have claimed them again since.
        if (cancelled) return;
        // Said on each card, never shown as zeros. Retry asks again.
        // Aborted but not cancelled: only the timeout above aborts it.
        const error = controller.signal.aborted
          ? 'The KSB figures took too long to load. Retry to load them.'
          : reason instanceof Error && reason.message ? reason.message : UNAVAILABLE_MESSAGE;
        const failed: Record<string, ProgrammeKsbStatsEntry> = {};
        batch.forEach(id => {
          requested.delete(id);
          delivered.add(id);
          failed[id] = { state: 'unavailable', error };
        });
        setById(prev => ({ ...prev, ...failed }));
      }
    };

    const batches: string[][] = [];
    for (let index = 0; index < wanted.length; index += PROGRAMME_KSB_STATS_BATCH_SIZE) {
      batches.push(wanted.slice(index, index + PROGRAMME_KSB_STATS_BATCH_SIZE));
    }
    void Promise.all(batches.map(runBatch)).finally(() => window.clearTimeout(timeout));
    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
      controller.abort();
      // Released now, not when the aborted request settles: the next run of
      // this effect (StrictMode's remount, or one more programme in the list)
      // happens first, and must ask again for what never arrived.
      wanted.forEach(id => { if (!delivered.has(id)) requested.delete(id); });
    };
  }, [idKey, visibility, enabled, attempt]);

  return useMemo(() => ({ byId, retry }), [byId, retry]);
}

/**
 * A programme row with its fetched KSB numbers merged in, and `ksbStatsState`
 * saying whether they are real: 'loading' until they arrive, 'unavailable'
 * (with `ksbStatsError`) when a read failed. The row's own KSB fields are
 * placeholders in both of those states and must not be shown as numbers.
 */
export function withProgrammeKsbStats<T extends Pick<CurriculumProgramme, 'id' | 'sourceId'>>(
  programme: T,
  view: ProgrammeKsbStatsView,
): T & Pick<CurriculumProgramme, 'ksbStatsState' | 'ksbStatsError'> {
  const entry = view.byId[String(programme.sourceId || programme.id || '').trim()];
  if (!entry) return { ...programme, ksbStatsState: 'loading' };
  if (entry.state === 'unavailable') return { ...programme, ksbStatsState: 'unavailable', ksbStatsError: entry.error };
  const found = entry.stats;
  // Named field by field rather than spread: the response also carries
  // `programmeId`, which is not part of a programme row and must not be grafted
  // onto one. `ksbTotal` is deliberately absent here — the list builds it from
  // the programme's KSB profile without reading anything extra, so the row
  // already has it right.
  return {
    ...programme,
    ksbStatsState: 'ready',
    ksbMapped: found.ksbMapped,
    learnerKsbProgressPercentage: found.learnerKsbProgressPercentage,
    learnerKsbConsumedWeight: found.learnerKsbConsumedWeight,
    learnerKsbExpectedWeight: found.learnerKsbExpectedWeight,
    learnerKsbLearnerCount: found.learnerKsbLearnerCount,
    learnerKsbCodesStarted: found.learnerKsbCodesStarted,
    learnerKsbCodesComplete: found.learnerKsbCodesComplete,
    learnerKsbCodesTotal: found.learnerKsbCodesTotal,
    learnerKsbAchievedCount: found.learnerKsbAchievedCount,
    learnerKsbTargetCount: found.learnerKsbTargetCount,
    learnerKsbAchievementPercentage: found.learnerKsbAchievementPercentage,
  };
}
