import type { ButtonHTMLAttributes } from "react";
import { cx } from "../../lib/cx";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "ghost";
}

const VARIANTS = {
  primary: "bg-royal text-white hover:bg-navy",
  secondary: "bg-white text-royal ring-1 ring-slate-300 hover:ring-royal",
  ghost: "text-slate-600 hover:bg-slate-100 hover:text-navy",
};

export function Button({ variant = "primary", className, type = "button", ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        "inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-xl px-5 py-2.5 text-sm font-semibold transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    />
  );
}
