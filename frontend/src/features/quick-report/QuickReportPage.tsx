import { ArrowRight } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Alert, Button, ChipGroup, Disclosure, FileDropzone, SelectField, TextAreaField, TextField } from "../../components/ui";
import { HospitalPicker } from "../hospitals/HospitalPicker";
import { ProgressPanel } from "./ProgressPanel";
import { SampleReport } from "./SampleReport";
import { useQuickReport } from "./useQuickReport";

export interface QuickReportPageProps {
  csrf: string;
  aiOn: boolean;
  maxUploadMb: number;
  problems: Record<string, string>;
  /** Staff and admins: the report is made for one of their hospitals. */
  pickHospital?: boolean;
  /** DEMO_MODE: show "See a sample report" (its route exists only in demo mode). */
  demo?: boolean;
}

const FILE_TYPES = ["application/pdf", "image/jpeg", "image/png"];
const GENDERS = [
  { value: "", label: "From your report" },
  { value: "female", label: "Female" },
  { value: "male", label: "Male" },
  { value: "other", label: "Other" },
];
const DIETS = [
  { value: "", label: "Vegetarian (default)" },
  { value: "nonveg", label: "Non-vegetarian" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "vegan", label: "Vegan" },
];

export function QuickReportPage({
  csrf,
  aiOn,
  maxUploadMb,
  problems,
  pickHospital = false,
  demo = false,
}: QuickReportPageProps) {
  const { phase, submit, fail } = useQuickReport(csrf);
  const [file, setFile] = useState<File | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [hospitalId, setHospitalId] = useState("");
  const [hospitalCount, setHospitalCount] = useState(0);
  const [hospitalError, setHospitalError] = useState("");
  const busy = phase.name !== "idle";
  const options = Object.entries(problems)
    .filter(([value]) => value !== "other")
    .map(([value, label]) => ({ value, label }));

  function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData();
    for (const [key, value] of new FormData(e.currentTarget)) {
      if (key === "hospital-choice") continue; // the picker's radios; sent once below as hospitalId
      if (typeof value === "string" && value.trim()) form.append(key, value.trim());
    }
    if (!file && !form.has("text")) return fail("Upload a lab report or type at least one value.");
    if (pickHospital && hospitalCount > 0 && !hospitalId) {
      setHospitalError("Select the hospital this report is for.");
      return fail("Select the hospital this report is for.");
    }
    if (hospitalId) form.append("hospitalId", hospitalId);
    if (!form.has("consent")) return fail("Please tick the consent box to continue.");
    form.delete("consent");
    if (file) form.append("file", file);
    selected.forEach((p) => form.append("problems", p));
    void submit(form);
  }

  return (
    <>
      <header className="max-w-2xl">
        <h1 className="text-3xl font-extrabold text-balance sm:text-4xl">Understand your lab report</h1>
        <p className="mt-3 text-base text-slate-700">
          Upload a PDF or photo from any lab, or type your values. Your Smart Lab Report explains each result in plain language.
        </p>
      </header>

      <div className="mt-8 grid items-start gap-10 lg:grid-cols-[minmax(0,1fr)_16rem]">
        <section aria-label="Create a report" className="rounded-2xl bg-white shadow-sm ring-1 ring-slate-200">
          {busy && <ProgressPanel phase={phase} aiOn={aiOn} />}
          {/* Hidden, not removed, so nothing typed is lost if the request fails. */}
          <form onSubmit={onSubmit} onChange={(e) => (e.target as HTMLElement).getAttribute("type") !== "file" && fail()} hidden={busy} className="space-y-6 p-5 sm:p-7">
            {pickHospital && (
              <HospitalPicker
                csrf={csrf}
                value={hospitalId}
                onLoaded={setHospitalCount}
                error={hospitalError}
                onChange={(id) => {
                  setHospitalId(id);
                  setHospitalError("");
                }}
              />
            )}
            <FileDropzone
              file={file}
              accept={FILE_TYPES}
              maxMb={maxUploadMb}
              title="Choose your lab report, or drop it here"
              hint={`PDF, JPG or PNG, up to ${maxUploadMb} MB`}
              onChange={(f) => {
                setFile(f);
                fail();
              }}
              onError={fail}
            />
            <TextAreaField
              label="Or type your values"
              name="text"
              rows={4}
              maxLength={5000}
              placeholder={"TSH 13.4\nLDL 184 mg/dL\nVitamin D 18 ng/mL"}
              hint="One per line. Units and ranges are optional; standard ranges are used when missing."
            />
            <Disclosure title="About you (optional)" hint="Name, age and gender are read from your report when printed on it.">
              <div className="grid gap-4 sm:grid-cols-3">
                <TextField label="Name" name="name" maxLength={120} autoComplete="name" placeholder="From your report" />
                <TextField label="Age" name="age" type="number" inputMode="numeric" min={1} max={120} placeholder="From your report" />
                <SelectField label="Gender" name="gender" options={GENDERS} />
                <TextField label="Height (cm)" name="heightCm" type="number" inputMode="decimal" step="0.1" min={50} max={250} placeholder="For BMI" />
                <TextField label="Weight (kg)" name="weightKg" type="number" inputMode="decimal" step="0.1" min={10} max={300} placeholder="For BMI" />
                <SelectField label="Diet" name="dietPreference" options={DIETS} />
              </div>
              <div className="mt-5">
                <ChipGroup legend="Health problems" options={options} selected={selected} onChange={setSelected} />
              </div>
            </Disclosure>
            <label className="flex cursor-pointer items-start gap-3 text-sm text-slate-700">
              <input type="checkbox" name="consent" className="mt-0.5 size-5 flex-none accent-royal" />
              {/* Same wording as wizard step 1 (src/app/templates/wizard/wizard.html): keep them in step. */}
              <span>
                I consent to Augastam reading my lab report to prepare this Smart Report. The file itself is not stored; only the
                test values read from it are kept. De-identified clinical values (no name or contact details) are sent to an AI
                service to draft diet and lifestyle guidance, which a doctor reviews. I can delete my report at any time.
              </span>
            </label>
            {phase.name === "idle" && phase.error && <Alert>{phase.error}</Alert>}
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <Button type="submit" className="px-7 text-base">Create my report</Button>
              <a href="/?mode=wizard" className="inline-flex min-h-11 items-center justify-center gap-1.5 text-sm font-semibold text-royal hover:underline">
                Check each value first <ArrowRight size={16} aria-hidden />
              </a>
            </div>
            {!aiOn && <p className="text-xs text-slate-600">AI reading is off. The built-in reader will be used.</p>}
          </form>
        </section>
        {demo && <SampleReport csrf={csrf} hospitalId={hospitalId} />}
      </div>
    </>
  );
}
