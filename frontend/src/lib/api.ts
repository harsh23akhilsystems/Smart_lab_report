/** The one response format of /api/v1 (docs/openapi.yaml). */
type ApiResponse<T> =
  | { requestId: string; status: "success"; data: T }
  | { requestId: string; status: "error"; error: { code: string; message: string; details: { field: string; issue: string }[] } };

export interface QuickReportResult {
  url: string;
  found: number;
  readByAi: number;
  messages: string[];
  patient: { name: string | null; age: number | null; gender: string | null };
}

const GENERIC = "Something went wrong. Please try again.";
/** Fields of the folded “About you” part: the person has to open it to see what is wrong. */
const ABOUT_YOU = ["name", "age", "gender", "heightCm", "weightKg", "dietPreference"];

function errorMessage<T>(body: ApiResponse<T> | null): string {
  if (body?.status !== "error") return GENERIC;
  const { code, message, details } = body.error;
  if (code === "RATE_LIMITED") return "Too many reports in a short time. Please wait a minute and try again.";
  if (details.some((d) => ABOUT_YOU.includes(d.field))) return "Please check the details under “About you” and try again.";
  return message || GENERIC;
}

export async function createQuickReport(form: FormData, csrf: string): Promise<QuickReportResult> {
  let res: Response;
  try {
    res = await fetch("/api/v1/quick-report", {
      method: "POST",
      body: form,
      headers: { "X-CSRF-Token": csrf, Accept: "application/json" },
    });
  } catch {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  const body = (await res.json().catch(() => null)) as ApiResponse<QuickReportResult> | null;
  if (!res.ok || body?.status !== "success") throw new Error(errorMessage(body));
  return body.data;
}
