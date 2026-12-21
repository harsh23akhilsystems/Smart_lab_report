import { BadgeCheck, Building2, Plus, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Alert, Button } from "../../components/ui";
import { cx } from "../../lib/cx";
import { listHospitals, type HospitalSummary } from "../../lib/hospitals";
import { AddHospitalDialog } from "./AddHospitalDialog";

interface Props {
  csrf: string;
  value: string;
  onChange: (id: string) => void;
  error?: string;
  onLoaded?: (count: number) => void;
}

/** Searchable hospital cards. Accreditation shows as verified only when an admin verified it. */
export function HospitalPicker({ csrf, value, onChange, error, onLoaded }: Props) {
  const [hospitals, setHospitals] = useState<HospitalSummary[] | null>(null);
  const [canAdd, setCanAdd] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);

  async function load(select?: string) {
    try {
      const data = await listHospitals();
      setHospitals(data.hospitals);
      setCanAdd(data.canAdd);
      onLoaded?.(data.hospitals.length);
      if (select) onChange(select);
      else if (data.hospitals.length === 1 && !value) onChange(data.hospitals[0]?.id ?? "");
    } catch (e) {
      setLoadError((e as Error).message);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = hospitals ?? [];
    if (!q) return list;
    return list.filter((h) => [h.name, h.labName ?? "", h.cityLine].some((s) => s.toLowerCase().includes(q)));
  }, [hospitals, query]);

  return (
    <fieldset aria-describedby={error ? "hospital-error" : undefined}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <legend className="text-sm font-semibold text-slate-800">Select hospital for report generation</legend>
        {canAdd && (
          <Button variant="ghost" className="min-h-9 px-3 py-1.5 text-royal" onClick={() => setAdding(true)}>
            <Plus size={16} aria-hidden /> Add your own hospital
          </Button>
        )}
      </div>
      <p className="mt-1 text-xs text-slate-600">The report and PDF carry this hospital's name, logo and lab details.</p>

      {loadError && <div className="mt-3"><Alert>{loadError}</Alert></div>}
      {hospitals === null && !loadError && <p className="mt-3 text-sm text-slate-600" role="status">Loading hospitals…</p>}

      {hospitals !== null && hospitals.length > 4 && (
        <label className="relative mt-3 block">
          <span className="sr-only">Search hospitals</span>
          <Search size={16} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by hospital, lab or city"
            className="block w-full rounded-xl border border-slate-300 bg-white py-2.5 pl-9 pr-3 text-base focus:border-royal focus:outline-none focus:ring-2 focus:ring-royal/30 sm:text-sm"
          />
        </label>
      )}

      {hospitals !== null && hospitals.length === 0 && (
        <p className="mt-3 rounded-xl bg-slate-50 p-4 text-sm text-slate-700 ring-1 ring-slate-200">
          You are not linked to a hospital yet. The report will use the standard Smart Lab branding.
          {canAdd ? " Add your hospital to print its own branding." : " Ask an admin to add you to your hospital."}
        </p>
      )}

      <div role="radiogroup" aria-label="Hospitals" className="mt-3 grid max-h-[22rem] gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
        {shown.map((h) => {
          const verified = h.accreditations.filter((a) => a.printed);
          const declared = h.accreditations.filter((a) => a.status === "SELF_DECLARED");
          const checked = value === h.id;
          return (
            <label
              key={h.id}
              className={cx(
                "flex cursor-pointer items-start gap-3 rounded-xl p-3 ring-1 transition-colors",
                checked ? "bg-royal/5 ring-2 ring-royal" : "bg-white ring-slate-200 hover:ring-slate-400",
              )}
            >
              <input type="radio" name="hospital-choice" value={h.id} checked={checked} onChange={() => onChange(h.id)} className="sr-only" />
              <span className="flex size-11 flex-none items-center justify-center overflow-hidden rounded-lg bg-slate-50 ring-1 ring-slate-200">
                {h.logoUrl ? <img src={h.logoUrl} alt="" className="size-full object-contain" /> : <Building2 size={20} aria-hidden className="text-slate-500" />}
              </span>
              <span className="min-w-0 text-sm">
                <span className="block font-semibold text-navy">{h.name}</span>
                {h.labName && <span className="block truncate text-xs text-slate-600">{h.labName}</span>}
                <span className="block truncate text-xs text-slate-500">{h.cityLine}</span>
                <span className="mt-1 flex flex-wrap gap-1">
                  {verified.map((a) => (
                    <span key={a.id} className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-[11px] font-semibold text-green-800">
                      <BadgeCheck size={12} aria-hidden /> {a.kind} verified
                    </span>
                  ))}
                  {declared.length > 0 && (
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700">
                      {declared.map((a) => a.kind).join(", ")}: self-declared, not verified
                    </span>
                  )}
                  {h.isDemo && <span className="rounded-full bg-amber/15 px-2 py-0.5 text-[11px] text-amber-900">Demo</span>}
                </span>
              </span>
            </label>
          );
        })}
      </div>
      {hospitals !== null && hospitals.length > 0 && shown.length === 0 && <p className="mt-2 text-sm text-slate-600">No hospital matches “{query}”.</p>}
      {error && <p id="hospital-error" className="mt-2 text-sm font-medium text-alert" role="alert">{error}</p>}

      {adding && (
        <AddHospitalDialog
          csrf={csrf}
          onClose={() => setAdding(false)}
          onCreated={(id) => {
            setAdding(false);
            void load(id);
          }}
        />
      )}
    </fieldset>
  );
}
