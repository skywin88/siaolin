import React, { ReactNode } from 'react'

/* ==========================================================================
   CLASSIC ATOMIC UI KIT FOR MEOPHIM ADMIN CMS
   1px borders, 4–6px border-radius, no large shadows, zero animations.
   ========================================================================== */

export interface AdmCardProps {
  title?: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
  padded?: boolean
}

export const AdmCard: React.FC<AdmCardProps> = ({
  title,
  subtitle,
  actions,
  children,
  className = '',
  padded = true,
}) => {
  return (
    <section
      className={`rounded-md border bg-[var(--adm-surface)] border-[var(--adm-border)] ${className}`}
    >
      {(title || subtitle || actions) && (
        <div className="px-5 py-3.5 border-b border-[var(--adm-border)] flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            {title && (
              <h3 className="adm-serif text-base font-bold text-[var(--adm-text)] leading-snug">
                {title}
              </h3>
            )}
            {subtitle && (
              <p className="text-xs text-[var(--adm-text-muted)] mt-0.5">
                {subtitle}
              </p>
            )}
          </div>
          {actions && <div className="flex items-center gap-2 shrink-0">{actions}</div>}
        </div>
      )}
      <div className={padded ? 'p-5' : ''}>{children}</div>
    </section>
  )
}

export interface AdmButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger'
  size?: 'sm' | 'md' | 'lg'
  loading?: boolean
  icon?: ReactNode
}

export const AdmButton: React.FC<AdmButtonProps> = ({
  variant = 'secondary',
  size = 'md',
  loading = false,
  icon,
  children,
  className = '',
  disabled,
  type = 'button',
  ...rest
}) => {
  const sizeClass =
    size === 'sm'
      ? 'px-2.5 py-1.5 text-xs'
      : size === 'lg'
      ? 'px-5 py-2.5 text-sm'
      : 'px-3.5 py-2 text-xs'

  const variantClass =
    variant === 'primary'
      ? 'bg-[var(--adm-accent)] text-[var(--adm-accent-fg)] border-[var(--adm-accent)] font-semibold hover:opacity-90'
      : variant === 'danger'
      ? 'bg-[var(--adm-danger-soft)] text-[var(--adm-danger)] border-[var(--adm-danger)] font-semibold hover:opacity-90'
      : variant === 'ghost'
      ? 'bg-transparent text-[var(--adm-text-muted)] border-transparent hover:bg-[var(--adm-hover)] hover:text-[var(--adm-text)] font-medium'
      : 'bg-[var(--adm-surface)] text-[var(--adm-text)] border-[var(--adm-border)] hover:bg-[var(--adm-hover)] font-medium'

  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={`inline-flex items-center justify-center gap-2 rounded border cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${sizeClass} ${variantClass} ${className}`}
      {...rest}
    >
      {icon && <span className="shrink-0">{icon}</span>}
      <span>{loading ? 'Đang xử lý...' : children}</span>
    </button>
  )
}

export interface AdmBadgeProps {
  tone?: 'default' | 'accent' | 'success' | 'warning' | 'danger'
  children: ReactNode
  className?: string
}

export const AdmBadge: React.FC<AdmBadgeProps> = ({
  tone = 'default',
  children,
  className = '',
}) => {
  const toneClass =
    tone === 'accent'
      ? 'bg-[var(--adm-accent-soft)] text-[var(--adm-accent)] border-[var(--adm-accent)]/40'
      : tone === 'success'
      ? 'bg-[var(--adm-success-soft)] text-[var(--adm-success)] border-[var(--adm-success)]/40'
      : tone === 'warning'
      ? 'bg-[var(--adm-warning-soft)] text-[var(--adm-warning)] border-[var(--adm-warning)]/40'
      : tone === 'danger'
      ? 'bg-[var(--adm-danger-soft)] text-[var(--adm-danger)] border-[var(--adm-danger)]/40'
      : 'bg-[var(--adm-surface-alt)] text-[var(--adm-text-muted)] border-[var(--adm-border)]'

  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] font-semibold whitespace-nowrap ${toneClass} ${className}`}
    >
      {children}
    </span>
  )
}

export interface AdmFieldProps {
  label: ReactNode
  hint?: ReactNode
  error?: ReactNode
  required?: boolean
  children: ReactNode
  className?: string
}

export const AdmField: React.FC<AdmFieldProps> = ({
  label,
  hint,
  error,
  required,
  children,
  className = '',
}) => {
  return (
    <div className={`space-y-1.5 ${className}`}>
      <label className="block text-xs font-semibold text-[var(--adm-text)]">
        {label}
        {required && <span className="text-[var(--adm-danger)] ml-1">*</span>}
      </label>
      {children}
      {error ? (
        <p className="text-[11px] text-[var(--adm-danger)] font-medium">{error}</p>
      ) : hint ? (
        <p className="text-[11px] text-[var(--adm-text-muted)]">{hint}</p>
      ) : null}
    </div>
  )
}

export interface AdmToggleProps {
  checked: boolean
  onChange: (checked: boolean) => void
  label?: ReactNode
  description?: ReactNode
  disabled?: boolean
}

export const AdmToggle: React.FC<AdmToggleProps> = ({
  checked,
  onChange,
  label,
  description,
  disabled = false,
}) => {
  return (
    <label
      className={`inline-flex items-start gap-3 select-none ${
        disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'
      }`}
    >
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => !disabled && onChange(!checked)}
        className={`mt-0.5 relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border ${
          checked
            ? 'bg-[var(--adm-accent)] border-[var(--adm-accent)]'
            : 'bg-[var(--adm-surface-alt)] border-[var(--adm-border)]'
        }`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 rounded-full bg-[var(--adm-surface)] border border-[var(--adm-border)] ${
            checked ? 'translate-x-4' : 'translate-x-0.5'
          }`}
        />
      </button>
      {(label || description) && (
        <span className="min-w-0">
          {label && (
            <span className="block text-xs font-semibold text-[var(--adm-text)]">
              {label}
            </span>
          )}
          {description && (
            <span className="block text-[11px] text-[var(--adm-text-muted)]">
              {description}
            </span>
          )}
        </span>
      )}
    </label>
  )
}

export interface AdmPageHeaderProps {
  title: ReactNode
  subtitle?: ReactNode
  badge?: ReactNode
  actions?: ReactNode
  className?: string
}

export const AdmPageHeader: React.FC<AdmPageHeaderProps> = ({
  title,
  subtitle,
  badge,
  actions,
  className = '',
}) => {
  return (
    <div
      className={`pb-4 mb-5 border-b border-[var(--adm-border)] flex flex-col sm:flex-row sm:items-end justify-between gap-3 ${className}`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2.5 flex-wrap">
          <h1 className="adm-serif text-xl sm:text-2xl font-bold text-[var(--adm-text)] leading-tight">
            {title}
          </h1>
          {badge}
        </div>
        {subtitle && (
          <p className="text-xs text-[var(--adm-text-muted)] mt-1 max-w-2xl">
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div className="flex items-center gap-2 shrink-0 flex-wrap">{actions}</div>}
    </div>
  )
}

export interface AdmStatCardProps {
  label: string
  value: ReactNode
  sub?: ReactNode
  icon?: ReactNode
  tone?: 'default' | 'accent' | 'success' | 'warning' | 'danger'
}

export const AdmStatCard: React.FC<AdmStatCardProps> = ({
  label,
  value,
  sub,
  icon,
  tone = 'default',
}) => {
  const accentColor =
    tone === 'accent'
      ? 'text-[var(--adm-accent)]'
      : tone === 'success'
      ? 'text-[var(--adm-success)]'
      : tone === 'warning'
      ? 'text-[var(--adm-warning)]'
      : tone === 'danger'
      ? 'text-[var(--adm-danger)]'
      : 'text-[var(--adm-text)]'

  return (
    <div className="rounded-md border border-[var(--adm-border)] bg-[var(--adm-surface)] p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--adm-text-muted)]">
          {label}
        </span>
        {icon && <span className={`text-sm ${accentColor}`}>{icon}</span>}
      </div>
      <div className={`adm-serif text-2xl font-bold mt-2 ${accentColor}`}>{value}</div>
      {sub && <div className="text-[11px] text-[var(--adm-text-muted)] mt-1">{sub}</div>}
    </div>
  )
}

export interface AdmTableColumn<T = any> {
  key: string
  label: ReactNode
  align?: 'left' | 'center' | 'right'
  className?: string
  render?: (row: T, index: number) => ReactNode
}

export interface AdmTableProps<T = any> {
  columns: AdmTableColumn<T>[]
  data: T[]
  rowKey?: (row: T, index: number) => string | number
  emptyText?: string
  className?: string
}

export function AdmTable<T = any>({
  columns,
  data,
  rowKey,
  emptyText = 'Không có dữ liệu.',
  className = '',
}: AdmTableProps<T>) {
  return (
    <div
      className={`overflow-x-auto rounded-md border border-[var(--adm-border)] bg-[var(--adm-surface)] ${className}`}
    >
      <table className="w-full text-left text-xs border-collapse">
        <thead>
          <tr className="border-b border-[var(--adm-border)] bg-[var(--adm-table-head)]">
            {columns.map((col) => (
              <th
                key={col.key}
                className={`py-2.5 px-3.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--adm-text-muted)] whitespace-nowrap ${
                  col.align === 'right'
                    ? 'text-right'
                    : col.align === 'center'
                    ? 'text-center'
                    : 'text-left'
                } ${col.className || ''}`}
              >
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--adm-border)]">
          {data.length === 0 ? (
            <tr>
              <td
                colSpan={columns.length}
                className="py-8 px-4 text-center text-xs text-[var(--adm-text-muted)] italic"
              >
                {emptyText}
              </td>
            </tr>
          ) : (
            data.map((row, idx) => (
              <tr key={rowKey ? rowKey(row, idx) : idx} className="hover:bg-[var(--adm-hover)]">
                {columns.map((col) => (
                  <td
                    key={col.key}
                    className={`py-2.5 px-3.5 text-[var(--adm-text)] ${
                      col.align === 'right'
                        ? 'text-right'
                        : col.align === 'center'
                        ? 'text-center'
                        : 'text-left'
                    } ${col.className || ''}`}
                  >
                    {col.render ? col.render(row, idx) : (row as any)?.[col.key] ?? '—'}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  )
}
