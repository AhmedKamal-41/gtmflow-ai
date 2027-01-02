import { Icon, type IconName } from "./Icon";

type Props = {
  children: React.ReactNode;
  padding?: "none" | "md";
  className?: string;
  // Optional header: pass a title to render a titled card section.
  title?: React.ReactNode;
  subtitle?: React.ReactNode;
  icon?: IconName;
  actions?: React.ReactNode;
};

export function Card({
  children,
  padding = "md",
  className = "",
  title,
  subtitle,
  icon,
  actions,
}: Props) {
  const hasHeader = title != null || actions != null;
  const pad = padding === "none" ? "" : "p-5";

  return (
    <div
      className={`min-w-0 rounded-xl border border-slate-200 bg-white shadow-card ${className}`}
    >
      {hasHeader && (
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 px-5 py-4">
          <div className="flex min-w-0 items-start gap-3">
            {icon && (
              <span className="mt-0.5 grid h-8 w-8 flex-none place-items-center rounded-lg bg-brand-50 text-brand-600">
                <Icon name={icon} className="h-4 w-4" />
              </span>
            )}
            <div>
              {title && (
                <h2 className="text-base font-semibold text-slate-900">{title}</h2>
              )}
              {subtitle && (
                <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>
              )}
            </div>
          </div>
          {actions && <div className="max-w-full">{actions}</div>}
        </div>
      )}
      <div className={pad}>{children}</div>
    </div>
  );
}
