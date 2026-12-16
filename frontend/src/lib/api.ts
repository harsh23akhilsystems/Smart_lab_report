export interface QuickReportResult {
  url: string;
  found: number;
  by_ai: number;
  patient: { name: string | null; age: number | null; gender: string | null };
}

const GENERIC = "Something went wrong. Please try again.";

/** FastAPI sends `detail` as a string for our own errors and as a list for validation errors. */
function errorMessage(status: number, body: unknown): string {
  if (status === 429) return "Too many reports in a short time. Please wait a minute and try again.";
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "Please check the details under “About you” and try again.";
  return GENERIC;
}

export async function createQuickReport(form: FormData, csrf: string): Promise<QuickReportResult> {
  let res: Response;
  try {
    res = await fetch("/api/quick-report", {
      method: "POST",
      body: form,
      headers: { "X-CSRF-Token": csrf, Accept: "application/json" },
    });
  } catch {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok || !body) throw new Error(errorMessage(res.status, body));
  return body as QuickReportResult;
}
