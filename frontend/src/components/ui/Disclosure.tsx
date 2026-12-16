import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";

export function Disclosure({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <details className="group rounded-xl ring-1 ring-slate-200">
      <summary className="flex min-h-14 items-center justify-between gap-4 rounded-xl px-4 py-3 hover:bg-slate-50">
        <span>
          <span className="block text-sm font-semibold text-navy">{title}</span>
          {hint && <span className="block text-xs text-slate-600">{hint}</span>}
        </span>
        <ChevronDown size={18} aria-hidden className="flex-none text-slate-500 transition-transform group-open:rotate-180 motion-reduce:transition-none" />
      </summary>
      <div className="border-t border-slate-200 p-4">{children}</div>
    </details>
  );
}
