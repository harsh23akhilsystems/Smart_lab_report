import { FileText, Upload, X } from "lucide-react";
import { useState, type DragEvent } from "react";
import { cx } from "../../lib/cx";

export interface FileDropzoneProps {
  file: File | null;
  accept: string[];
  maxMb: number;
  title: string;
  hint: string;
  onChange: (file: File | null) => void;
  onError: (message: string) => void;
}

const size = (bytes: number) => (bytes < 1048576 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1048576).toFixed(1)} MB`);

export function FileDropzone({ file, accept, maxMb, title, hint, onChange, onError }: FileDropzoneProps) {
  const [over, setOver] = useState(false);

  function pick(f: File | undefined) {
    if (!f) return;
    if (!accept.includes(f.type)) return onError("Please choose a PDF, JPG or PNG file.");
    if (f.size > maxMb * 1048576) return onError(`Files must be ${maxMb} MB or smaller.`);
    onChange(f);
  }

  const drag = (active: boolean) => (e: DragEvent) => {
    e.preventDefault();
    setOver(active);
  };

  if (file) {
    return (
      <div className="flex items-center gap-3 rounded-xl bg-success/8 p-4 ring-1 ring-success/40">
        <FileText size={24} aria-hidden className="flex-none text-teal-800" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-navy">{file.name}</p>
          <p className="text-xs text-slate-600">{size(file.size)} · ready to read</p>
        </div>
        <button
          type="button"
          aria-label={`Remove ${file.name}`}
          onClick={() => onChange(null)}
          className="inline-flex size-11 flex-none cursor-pointer items-center justify-center rounded-lg text-slate-600 hover:bg-white hover:text-navy"
        >
          <X size={18} aria-hidden />
        </button>
      </div>
    );
  }

  return (
    <label
      onDragEnter={drag(true)}
      onDragOver={drag(true)}
      onDragLeave={drag(false)}
      onDrop={(e) => {
        drag(false)(e);
        pick(e.dataTransfer.files[0]);
      }}
      className={cx(
        "flex min-h-44 cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
        "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-royal",
        over ? "border-royal bg-royal/8" : "border-slate-300 bg-canvas hover:border-royal",
      )}
    >
      <Upload size={28} aria-hidden className="text-royal" />
      <span className="mt-3 font-semibold text-navy">{title}</span>
      <span className="mt-1 text-sm text-slate-600">{hint}</span>
      <input
        type="file"
        accept={accept.join(",")}
        className="sr-only"
        onChange={(e) => {
          pick(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </label>
  );
}
