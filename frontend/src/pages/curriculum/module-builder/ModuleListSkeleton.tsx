/**
 * Placeholder cards for a Module Builder catalogue list that has not been read
 * yet. Shared by every catalogue tab (Active, All modules, Free courses) so the
 * list area always fills the same way while it loads.
 */
export function ModuleListSkeleton() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 6 }).map((_, index) => (
        <div key={index} className="rounded-xl border border-background-200 bg-background-50 p-4 animate-pulse">
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_280px_auto] lg:items-center">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <span className="h-9 w-9 rounded-lg bg-background-200"></span>
                <div className="space-y-2">
                  <span className="block h-3 w-44 rounded bg-background-200"></span>
                  <span className="block h-2.5 w-32 rounded bg-background-200"></span>
                </div>
              </div>
              <div className="flex gap-2">
                <span className="h-6 w-24 rounded-full bg-background-200"></span>
                <span className="h-6 w-20 rounded-full bg-background-200"></span>
                <span className="h-6 w-24 rounded-full bg-background-200"></span>
              </div>
            </div>
            <span className="h-16 rounded-xl bg-background-200"></span>
            <div className="flex gap-2 lg:justify-end">
              <span className="h-8 w-16 rounded-lg bg-background-200"></span>
              <span className="h-8 w-8 rounded-md bg-background-200"></span>
              <span className="h-8 w-8 rounded-md bg-background-200"></span>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}
