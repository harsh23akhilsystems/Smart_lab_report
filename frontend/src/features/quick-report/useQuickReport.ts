import { useEffect, useState } from "react";
import { createQuickReport, type QuickReportResult } from "../../lib/api";

export type Phase = { name: "idle"; error?: string } | { name: "working"; seconds: number } | { name: "done"; result: QuickReportResult };

/** Sends the form, counts real elapsed seconds, then opens the new report. */
export function useQuickReport(csrf: string) {
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const working = phase.name === "working";

  useEffect(() => {
    if (!working) return;
    const started = Date.now();
    const t = setInterval(
      () => setPhase((p) => (p.name === "working" ? { name: "working", seconds: Math.floor((Date.now() - started) / 1000) } : p)),
      1000,
    );
    return () => clearInterval(t);
  }, [working]);

  // Browser "Back" may restore this page from memory in its finished state.
  useEffect(() => {
    const reset = (e: PageTransitionEvent) => e.persisted && setPhase({ name: "idle" });
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, []);

  async function submit(form: FormData) {
    setPhase({ name: "working", seconds: 0 });
    try {
      const result = await createQuickReport(form, csrf);
      setPhase({ name: "done", result });
      window.location.assign(result.url);
    } catch (e) {
      setPhase({ name: "idle", error: e instanceof Error ? e.message : "Something went wrong. Please try again." });
    }
  }

  return { phase, submit, fail: (error?: string) => setPhase({ name: "idle", error }) };
}
