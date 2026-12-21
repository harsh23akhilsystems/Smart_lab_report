/** /api/v1/hospitals (docs/specs/hospitals.md). */

export interface Accreditation {
  id: string;
  kind: string;
  name: string;
  certificateNo: string;
  validUntil: string | null;
  status: "SELF_DECLARED" | "VERIFIED" | "REJECTED";
  printed: boolean;
  hasCertificate: boolean;
}

export interface HospitalSummary {
  id: string;
  name: string;
  labName: string | null;
  cityLine: string;
  logoUrl: string | null;
  isDemo: boolean;
  accreditations: Accreditation[];
}

interface ErrorDetail {
  field: string;
  issue: string;
}

/** An API error with the fields it names, so a form can mark them. */
export class ApiFormError extends Error {
  constructor(
    message: string,
    readonly fields: ErrorDetail[] = [],
  ) {
    super(message);
  }
}

type Envelope<T> =
  | { status: "success"; data: T }
  | { status: "error"; error: { code: string; message: string; details: ErrorDetail[] } };

async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, headers: { Accept: "application/json", ...init.headers } });
  } catch {
    throw new ApiFormError("Could not reach the server. Check your connection and try again.");
  }
  const body = (await res.json().catch(() => null)) as Envelope<T> | null;
  if (body?.status === "success") return body.data;
  if (body?.status === "error") throw new ApiFormError(body.error.message, body.error.details);
  throw new ApiFormError("Something went wrong. Please try again.");
}

export function listHospitals(): Promise<{ hospitals: HospitalSummary[]; canAdd: boolean }> {
  return call("/api/v1/hospitals");
}

export function createHospital(form: FormData, csrf: string): Promise<{ id: string; name: string }> {
  return call("/api/v1/hospitals", { method: "POST", body: form, headers: { "X-CSRF-Token": csrf } });
}
