import { Check } from "lucide-react";
import { cx } from "../../lib/cx";

export interface ChipGroupProps {
  legend: string;
  options: { value: string; label: string }[];
  selected: string[];
  onChange: (selected: string[]) => void;
}

/** Multi-select chips. Selection is shown by a tick as well as colour. */
export function ChipGroup({ legend, options, selected, onChange }: ChipGroupProps) {
  const toggle = (v: string) => onChange(selected.includes(v) ? selected.filter((s) => s !== v) : [...selected, v]);
  return (
    <fieldset>
      <legend className="mb-2 text-sm font-medium text-slate-700">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map(({ value, label }) => {
          const on = selected.includes(value);
          return (
            <button
              key={value}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(value)}
              className={cx(
                "inline-flex min-h-10 cursor-pointer items-center gap-1.5 rounded-full px-3.5 text-sm ring-1 transition-colors",
                on ? "bg-royal text-white ring-royal" : "bg-white text-slate-700 ring-slate-300 hover:ring-royal",
              )}
            >
              {on && <Check size={14} aria-hidden />}
              {label}
            </button>
          );
        })}
      </div>
    </fieldset>
  );
}
