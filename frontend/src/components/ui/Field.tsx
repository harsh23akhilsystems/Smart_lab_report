import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { cx } from "../../lib/cx";

const CONTROL =
  "block w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-base text-slate-900 transition-colors sm:text-sm " +
  "placeholder:text-slate-500 hover:border-slate-400 focus:border-royal focus:outline-none focus:ring-2 focus:ring-royal/30";

interface FieldProps {
  label: string;
  hint?: ReactNode;
}

function Field({ label, hint, id, children }: FieldProps & { id: string; children: ReactNode }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-slate-700">{label}</label>
      {children}
      {hint && <p id={`${id}-hint`} className="mt-1.5 text-xs text-slate-600">{hint}</p>}
    </div>
  );
}

export function TextField({ label, hint, className, ...rest }: FieldProps & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <Field label={label} hint={hint} id={id}>
      <input id={id} aria-describedby={hint ? `${id}-hint` : undefined} className={cx(CONTROL, className)} {...rest} />
    </Field>
  );
}

export function TextAreaField({ label, hint, className, ...rest }: FieldProps & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId();
  return (
    <Field label={label} hint={hint} id={id}>
      <textarea id={id} aria-describedby={hint ? `${id}-hint` : undefined} className={cx(CONTROL, className)} {...rest} />
    </Field>
  );
}

export interface SelectOption {
  value: string;
  label: string;
}

export function SelectField({ label, hint, options, className, ...rest }: FieldProps & { options: SelectOption[] } & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <Field label={label} hint={hint} id={id}>
      <select id={id} aria-describedby={hint ? `${id}-hint` : undefined} className={cx(CONTROL, className)} {...rest}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </Field>
  );
}
