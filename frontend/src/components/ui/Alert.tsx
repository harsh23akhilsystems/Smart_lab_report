import { CircleAlert } from "lucide-react";
import type { ReactNode } from "react";

export function Alert({ children }: { children: ReactNode }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-xl bg-alert/8 p-4 text-sm text-red-900 ring-1 ring-alert/30">
      <CircleAlert size={18} aria-hidden className="mt-0.5 flex-none" />
      <p>{children}</p>
    </div>
  );
}
