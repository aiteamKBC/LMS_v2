/** Drops a removed learner from the open progress roster, but only when that
 * roster still belongs to the module the removal was made for. A removal that
 * completes after the user has opened another module must leave the newer
 * roster alone. */
export function withoutRemovedLearner<
  T extends { target: { scope: string; id: string }; assignedLearners: { id: string | number }[] },
>(current: T | null, removedFrom: { scope: string; id: string }, learnerId: string): T | null {
  if (!current) return current;
  if (current.target.scope !== removedFrom.scope || current.target.id !== removedFrom.id) return current;
  return { ...current, assignedLearners: current.assignedLearners.filter(row => String(row.id) !== learnerId) };
}
