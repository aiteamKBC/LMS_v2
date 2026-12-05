/** Rebase local review answers only when no question changed differently on both sides. */
export function mergeMigratedReviewAnswers(
  saved: Record<string, unknown>,
  local: Record<string, unknown>,
  latest: Record<string, unknown>,
): { answers: Record<string, unknown>; conflicts: string[] } {
  const answers: Record<string, unknown> = {};
  const conflicts: string[] = [];
  const same = (a: Record<string, unknown>, b: Record<string, unknown>, key: string) =>
    Object.prototype.hasOwnProperty.call(a, key) === Object.prototype.hasOwnProperty.call(b, key)
    && JSON.stringify(a[key]) === JSON.stringify(b[key]);

  for (const key of new Set([...Object.keys(saved), ...Object.keys(local), ...Object.keys(latest)])) {
    const localChanged = !same(local, saved, key);
    const latestChanged = !same(latest, saved, key);
    if (localChanged && latestChanged && !same(local, latest, key)) {
      conflicts.push(key);
      continue;
    }
    const source = localChanged ? local : latest;
    if (Object.prototype.hasOwnProperty.call(source, key)) answers[key] = source[key];
  }
  return { answers, conflicts };
}
