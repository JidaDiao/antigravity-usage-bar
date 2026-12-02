/** Skeleton placeholders that mirror the dashboard layout while data loads. */
export function DashboardSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true" aria-label="正在加载看板">
      <div className="grid gap-4 lg:grid-cols-2">
        {[0, 1].map((i) => (
          <div key={i} className="panel-card p-5 space-y-4">
            <div className="skeleton h-4 w-32" />
            <div className="skeleton h-9 w-full rounded-[12px]" />
            <div className="skeleton h-9 w-4/5 rounded-[12px]" />
          </div>
        ))}
      </div>
      <div className="panel-card p-5 sm:p-6 space-y-5">
        <div className="flex items-end gap-4">
          <div className="skeleton h-11 w-44" />
          <div className="skeleton h-4 w-40" />
        </div>
        <div className="skeleton h-2.5 w-full max-w-[560px] rounded-full" />
        <div className="flex items-end gap-2 h-40 pt-4">
          {Array.from({ length: 14 }).map((_, i) => (
            <div key={i} className="skeleton flex-1 rounded-t-md" style={{ height: `${30 + ((i * 37) % 60)}%` }} />
          ))}
        </div>
      </div>
      <div className="panel-card p-5 space-y-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="flex items-center gap-3">
            <div className="skeleton h-10 w-10 rounded-full" />
            <div className="flex-1 space-y-2">
              <div className="skeleton h-3.5 w-28" />
              <div className="skeleton h-2 w-full rounded-full" />
            </div>
            <div className="skeleton h-5 w-16" />
          </div>
        ))}
      </div>
    </div>
  );
}
