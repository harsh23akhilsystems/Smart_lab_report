import type { Phase } from "./useQuickReport";

/** Shows only what we know: that work is running, for how long, and the final count. */
export function ProgressPanel({ phase, aiOn }: { phase: Exclude<Phase, { name: "idle" }>; aiOn: boolean }) {
  const done = phase.name === "done";
  return (
    <div className="flex min-h-80 flex-col items-center justify-center px-6 py-12 text-center">
      <div role="status">
        <p className="font-heading text-xl font-bold text-navy">
          {done ? `Found ${phase.result.found} test ${phase.result.found === 1 ? "value" : "values"}` : "Preparing your report"}
        </p>
        <p className="mt-2 max-w-sm text-sm text-slate-600">
          {done ? "Opening your Smart Lab Report…" : aiOn ? "This can take about a minute. Please keep this page open." : "This usually takes a few seconds."}
        </p>
      </div>
      <div aria-hidden className="mt-6 h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-slate-200">
        <div className={done ? "h-full w-full bg-success" : "progress-slide h-full w-1/3 rounded-full bg-royal"} />
      </div>
      {phase.name === "working" && <p aria-hidden className="mt-3 text-xs tabular-nums text-slate-600">{phase.seconds} s</p>}
    </div>
  );
}
