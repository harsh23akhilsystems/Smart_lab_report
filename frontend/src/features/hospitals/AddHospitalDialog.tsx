import { Info, Plus, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { Alert, Button, SelectField, TextField } from "../../components/ui";
import { ApiFormError, createHospital } from "../../lib/hospitals";

const KINDS = [
  { value: "NABL", label: "NABL" },
  { value: "NABH", label: "NABH" },
  { value: "ISO", label: "ISO" },
  { value: "OTHER", label: "Other" },
];
const MAX_ACC = 5;
const LOGO_TYPES = "image/png,image/jpeg";
const CERT_TYPES = "application/pdf,image/png,image/jpeg";

interface AccRow {
  key: number;
  kind: string;
  name: string;
  certificateNo: string;
  validUntil: string;
  file: File | null;
}

interface Props {
  csrf: string;
  onClose: () => void;
  onCreated: (id: string) => void;
}

/** "+ Add your own hospital". Accreditation entered here is saved as self-declared: an admin verifies
 *  it before any report shows it. */
export function AddHospitalDialog({ csrf, onClose, onCreated }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [accMode, setAccMode] = useState<"add" | "none">("add");
  const [rows, setRows] = useState<AccRow[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const d = dialog.current;
    d?.showModal();
    return () => d?.close();
  }, []);

  function addRow() {
    setRows((r) => [...r, { key: Date.now(), kind: "NABL", name: "", certificateNo: "", validUntil: "", file: null }]);
  }
  function update(key: number, patch: Partial<AccRow>) {
    setRows((r) => r.map((x) => (x.key === key ? { ...x, ...patch } : x)));
  }

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    e.stopPropagation(); // React events bubble through the portal to the upload form
    const form = new FormData();
    for (const [k, v] of new FormData(e.currentTarget)) {
      if (typeof v === "string") {
        if (v.trim()) form.append(k, v.trim());
      } else if (v.size > 0) {
        form.append(k, v);
      }
    }
    const acc = accMode === "none" ? [] : rows.filter((r) => r.certificateNo.trim() || r.name.trim() || r.file);
    form.append("noAccreditation", String(accMode === "none"));
    form.append(
      "accreditations",
      JSON.stringify(
        acc.map((r, i) => ({
          kind: r.kind,
          name: r.kind === "OTHER" ? r.name.trim() : "",
          certificateNo: r.certificateNo.trim(),
          validUntil: r.validUntil || null,
          certificateFile: r.file ? `certificate${i}` : null,
        })),
      ),
    );
    acc.forEach((r, i) => r.file && form.append(`certificate${i}`, r.file));
    setSaving(true);
    setErrors({});
    setMessage("");
    try {
      const h = await createHospital(form, csrf);
      onCreated(h.id);
    } catch (err) {
      const fields = err instanceof ApiFormError ? err.fields : [];
      setErrors(Object.fromEntries(fields.map((f) => [f.field, f.issue])));
      setMessage(fields.length ? "Please check the marked fields." : (err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const err = (f: string) => errors[f];
  const accErr = (i: number, f: string) => errors[`accreditations[${i}].${f}`] ?? (f === "name" ? errors[`accreditations[${i}]`] : undefined);

  // Rendered into <body>: a form may not sit inside the upload form.
  return createPortal(
    <dialog
      ref={dialog}
      onCancel={onClose}
      aria-labelledby="add-hospital-title"
      className="m-auto max-h-[92vh] w-[min(46rem,calc(100vw-1.5rem))] overflow-y-auto rounded-2xl p-0 shadow-2xl backdrop:bg-navy/50"
    >
      <form onSubmit={onSubmit} onChange={(e) => e.stopPropagation()} className="space-y-6 p-5 sm:p-7" noValidate>
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 id="add-hospital-title" className="text-xl font-extrabold text-navy">Add your own hospital</h2>
            <p className="mt-1 text-sm text-slate-600">These details print on the reports you make for this hospital.</p>
          </div>
          <Button variant="ghost" aria-label="Close" className="min-h-9 px-2" onClick={onClose}><X size={18} aria-hidden /></Button>
        </div>

        <section className="space-y-4">
          <h3 className="text-sm font-bold uppercase tracking-wide text-slate-500">Hospital</h3>
          <TextField label="Hospital name *" name="name" required maxLength={120} error={err("name")} />
          <FileField label="Hospital logo" name="hospitalLogo" accept={LOGO_TYPES} error={err("hospitalLogo")} hint="PNG or JPG, up to 2 MB. Leave empty to print the name only." />
          <TextField label="Address *" name="address" required maxLength={300} error={err("address")} />
          <div className="grid gap-4 sm:grid-cols-3">
            <TextField label="Phone *" name="phone" type="tel" required maxLength={20} error={err("phone")} />
            <TextField label="Email *" name="email" type="email" required maxLength={200} error={err("email")} />
            <TextField label="Website" name="website" maxLength={200} placeholder="Optional" error={err("website")} />
          </div>
        </section>

        <section className="space-y-4">
          <h3 className="text-sm font-bold uppercase tracking-wide text-slate-500">Laboratory</h3>
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField label="Lab name *" name="labName" required maxLength={120} error={err("labName")} />
            <FileField label="Lab logo" name="labLogo" accept={LOGO_TYPES} error={err("labLogo")} hint="Optional" />
          </div>
          <TextField label="Lab address" name="labAddress" maxLength={300} placeholder="If different from the hospital" error={err("labAddress")} />
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField label="Lab phone" name="labPhone" type="tel" maxLength={20} error={err("labPhone")} />
            <TextField label="Lab email" name="labEmail" type="email" maxLength={200} error={err("labEmail")} />
          </div>
        </section>

        <section className="space-y-4">
          <h3 className="text-sm font-bold uppercase tracking-wide text-slate-500">Hospital accreditation / certifications</h3>
          <p className="flex gap-2 rounded-xl bg-royal/5 p-3 text-sm text-slate-700 ring-1 ring-royal/20">
            <Info size={18} aria-hidden className="mt-0.5 flex-none text-royal" />
            <span>
              What you enter here is saved as <strong>self-declared</strong>. It appears on reports only after an admin checks the
              certificate and marks it verified.
            </span>
          </p>
          <div className="flex flex-wrap gap-4 text-sm">
            <label className="flex items-center gap-2"><input type="radio" checked={accMode === "add"} onChange={() => setAccMode("add")} className="size-4 accent-royal" /> Add certifications</label>
            <label className="flex items-center gap-2"><input type="radio" checked={accMode === "none"} onChange={() => setAccMode("none")} className="size-4 accent-royal" /> No accreditation</label>
          </div>
          {accMode === "add" && (
            <div className="space-y-3">
              {rows.map((r, i) => (
                <div key={r.key} className="rounded-xl p-4 ring-1 ring-slate-200">
                  <div className="grid gap-3 sm:grid-cols-[8rem_1fr_1fr]">
                    <SelectField label="Type" options={KINDS} value={r.kind} onChange={(e) => update(r.key, { kind: e.target.value })} error={accErr(i, "kind")} />
                    {r.kind === "OTHER" ? (
                      <TextField label="Certification name *" value={r.name} maxLength={80} onChange={(e) => update(r.key, { name: e.target.value })} error={accErr(i, "name")} />
                    ) : (
                      <div className="hidden sm:block" />
                    )}
                    <TextField label="Certificate / licence no. *" value={r.certificateNo} maxLength={60} onChange={(e) => update(r.key, { certificateNo: e.target.value })} error={accErr(i, "certificateNo")} />
                    <TextField label="Valid until" type="date" value={r.validUntil} onChange={(e) => update(r.key, { validUntil: e.target.value })} error={accErr(i, "validUntil")} hint="Optional" />
                    <FileField label="Certificate" accept={CERT_TYPES} onFile={(f) => update(r.key, { file: f })} error={err(`certificate${i}`)} hint="PDF, PNG or JPG, up to 5 MB. Optional." />
                    <div className="flex items-end justify-end">
                      <Button variant="ghost" className="text-slate-600" onClick={() => setRows((x) => x.filter((y) => y.key !== r.key))}>
                        <Trash2 size={16} aria-hidden /> Remove
                      </Button>
                    </div>
                  </div>
                </div>
              ))}
              {rows.length < MAX_ACC && (
                <Button variant="secondary" onClick={addRow}><Plus size={16} aria-hidden /> Add a certification</Button>
              )}
              {err("accreditations") && <p className="text-sm text-alert">{err("accreditations")}</p>}
            </div>
          )}
        </section>

        {message && <Alert>{message}{err("hospital") ? ` ${err("hospital")}` : ""}</Alert>}
        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save hospital"}</Button>
        </div>
      </form>
    </dialog>,
    document.body,
  );
}

function FileField({ label, name, accept, hint, error, onFile }: { label: string; name?: string; accept: string; hint?: string; error?: string; onFile?: (f: File | null) => void }) {
  return (
    <label className="block text-sm">
      <span className="mb-1.5 block font-medium text-slate-700">{label}</span>
      <input
        type="file"
        name={name}
        accept={accept}
        onChange={(e) => onFile?.(e.target.files?.[0] ?? null)}
        className="block w-full text-sm text-slate-700 file:mr-3 file:cursor-pointer file:rounded-lg file:border-0 file:bg-royal/10 file:px-3 file:py-2 file:font-semibold file:text-royal hover:file:bg-royal/15"
      />
      {error ? <span className="mt-1.5 block text-xs font-medium text-alert">{error}</span> : hint && <span className="mt-1.5 block text-xs text-slate-600">{hint}</span>}
    </label>
  );
}
