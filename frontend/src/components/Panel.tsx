import type { ReactNode } from 'react'

export function Panel({ title, sub, right, children, className = '' }: { title: string; sub?: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-[3px] border border-line bg-panel ${className}`}>
      <header className="flex h-7 shrink-0 items-center gap-2 border-b border-line px-2.5 text-[10.5px] uppercase tracking-[0.14em]">
        <span className="h-1.5 w-1.5 rounded-full bg-ink/80" />
        <span className="font-semibold text-ink">{title}</span>
        {sub && <span className="truncate text-dim">· {sub}</span>}
        <span className="ml-auto flex items-center gap-2">{right}</span>
      </header>
      <div className="relative min-h-0 flex-1">{children}</div>
    </section>
  )
}

export function Badge({ children, tone = 'dim' }: { children: ReactNode; tone?: 'buy' | 'sell' | 'warn' | 'info' | 'dim' }) {
  const map = {
    buy: 'border-buy/50 text-buy bg-buy/10', sell: 'border-sell/50 text-sell bg-sell/10', warn: 'border-warn/60 text-warn bg-warn/10',
    info: 'border-info/50 text-info bg-info/10', dim: 'border-line text-mute bg-panel2',
  }
  return <span className={`inline-flex h-[17px] items-center rounded-[2px] border px-1.5 text-[9.5px] font-semibold uppercase tracking-wider ${map[tone]}`}>{children}</span>
}

export function Stat({ label, value, tone, small }: { label: string; value: ReactNode; tone?: 'buy' | 'sell' | 'warn' | 'info'; small?: boolean }) {
  const color = tone === 'buy' ? 'text-buy' : tone === 'sell' ? 'text-sell' : tone === 'warn' ? 'text-warn' : tone === 'info' ? 'text-info' : 'text-ink'
  return (
    <div className="min-w-0">
      <div className="truncate text-[9.5px] uppercase tracking-[0.12em] text-dim">{label}</div>
      <div className={`num truncate ${small ? 'text-[13px]' : 'text-[17px]'} font-semibold leading-tight ${color}`}>{value}</div>
    </div>
  )
}
