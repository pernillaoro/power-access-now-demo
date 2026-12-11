import type { ReactNode } from 'react'
import { ACCENT, css } from '../lib/colors'
import {
  ASSUMED_COS_PHI, ASSUMED_VOLTAGE_V, CATEGORY, PRIORITIES, PRIORITY_1_MIN_KW, PRIORITY_2_MIN_KW,
  POWER_STEPS_KW, SIZE_STEPS_M2, formatKw, type Filters, type Priority, type View,
} from '../lib/sites'
import { RangeSlider } from './RangeSlider'
import { Section } from './Panel'

const VIEWS: { key: View; label: string; hint: string }[] = [
  { key: 'ranking', label: 'Ranking', hint: 'At least one full 100 kW block free today: stated in the listing, or the installed connection of a vacant unit (the team\'s judgement). Highest exact kW first.' },
  { key: 'verify', label: 'Needs verification', hint: 'The listing gives a connection, transformer or fuse size, or capacity without a figure. What is free today is unknown: ask the owner or grid operator.' },
  { key: 'all', label: 'All', hint: 'Every site whose listing mentions power, including those under 100 kW.' },
]

interface Props {
  filters: Filters
  onFilters: (f: Filters) => void
  counts: Record<View, number>
  priorityCounts: Record<Priority, number>
  powerCounts: number[]
  sizeCounts: number[]
  /** Stored sites without power info that can be drawn (null until loaded). */
  otherCount: number | null
  newsCount: number | null
}

export function FilterPanel({ filters: f, onFilters, counts, priorityCounts, powerCounts, sizeCounts, otherCount, newsCount }: Props) {
  const set = (patch: Partial<Filters>) => onFilters({ ...f, ...patch })
  const togglePriority = (b: Priority) =>
    set({ priorities: f.priorities.includes(b) ? f.priorities.filter((x) => x !== b) : [...f.priorities, b] })
  return (
    <aside className="flex w-[320px] shrink-0 flex-col gap-7 overflow-y-auto border-r border-ink-700 bg-ink-900 px-6 py-7">
      <header>
        <div className="flex items-center gap-3">
          <BoltIcon />
          <h1 className="text-2xl font-semibold tracking-tight">EnergyAds</h1>
        </div>
        <p className="mt-2 text-[15px] leading-snug text-muted">
          Industrial sites for rent or sale, ranked by how many <span className="text-fg">100 kW blocks</span> a new
          user can draw today.
        </p>
      </header>

      <Section title="View">
        <div className="space-y-1.5" role="radiogroup" aria-label="View">
          {VIEWS.map((v) => {
            const active = f.view === v.key
            return (
              <button
                key={v.key}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => set({ view: v.key })}
                className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-[15px] transition-colors ${
                  active ? 'border-accent bg-accent/10 font-medium' : 'border-ink-700 hover:bg-ink-700'
                }`}
              >
                {v.label}
                <span className={`tabular-nums ${active ? 'text-accent' : 'text-muted'}`}>{counts[v.key]}</span>
              </button>
            )
          })}
        </div>
        <p className="text-sm leading-relaxed text-muted">{VIEWS.find((v) => v.key === f.view)?.hint}</p>
      </Section>

      <Section
        title="Connection priority"
        aside={
          f.priorities.length > 0 && (
            <button type="button" onClick={() => set({ priorities: [] })} className="text-xs text-accent hover:underline">
              Show all
            </button>
          )
        }
      >
        <ul className="space-y-1">
          {PRIORITIES.map((b) => {
            const on = f.priorities.length === 0 || f.priorities.includes(b.key)
            return (
              <li key={b.key}>
                <button
                  type="button"
                  aria-pressed={f.priorities.includes(b.key)}
                  onClick={() => togglePriority(b.key)}
                  title="Click to show only the priorities you pick"
                  className={`grid w-full grid-cols-[0.875rem_1fr_auto] items-center gap-x-3 rounded-lg border px-3 py-1.5 text-left transition-colors ${
                    f.priorities.includes(b.key) ? 'border-accent/70 bg-accent/10' : 'border-transparent hover:bg-ink-700'
                  } ${on ? '' : 'opacity-40'}`}
                >
                  <span className="h-3.5 w-3.5 rounded-full" style={{ background: css(b.color) }} />
                  <span className="text-[15px]">
                    {b.label}
                    <span className="block text-xs text-muted">{b.range}</span>
                  </span>
                  <span className="tabular-nums text-muted">{priorityCounts[b.key]}</span>
                </button>
              </li>
            )
          })}
        </ul>
        <details className="rounded-lg border border-ink-700 bg-ink-800/60 px-3 py-2 text-sm leading-relaxed">
          <summary className="cursor-pointer font-medium text-muted hover:text-fg">How priority is set</summary>
          <ol className="mt-2 list-decimal space-y-1.5 pl-4 text-fg/90">
            <li>
              Every size becomes kW: MW × 1,000; kW as is; amperes as{' '}
              <span className="whitespace-nowrap font-mono text-[13px] text-accent">√3 × U × I × cos φ</span>.
            </li>
            <li>
              Priority from that kW only: 1 at ≥ {PRIORITY_1_MIN_KW} kW, 2 at {PRIORITY_2_MIN_KW}–{PRIORITY_1_MIN_KW} kW,
              3 below.
            </li>
          </ol>
          <p className="mt-2 text-amber-300/90">
            Amperes assume {ASSUMED_VOLTAGE_V} V and cos φ {ASSUMED_COS_PHI}: listings rarely give a voltage. On 10 kV
            the same amperes would be 25× more power.
          </p>
          <p className="mt-1 text-muted">
            The thresholds are placeholders and sit between standard fuse sizes (63/80 A, 630/800 A).
          </p>
        </details>
      </Section>

      <Section title="Power">
        <RangeSlider
          label="Power"
          steps={POWER_STEPS_KW}
          value={f.power}
          onChange={(power) => set({ power })}
          format={(v) => (v === 0 ? '0' : formatKw(v))}
          counts={powerCounts}
        />
        <p className="text-xs text-muted">kW free today, else the connection; amperes converted at 400 V.</p>
      </Section>

      <Section title="Size">
        <RangeSlider
          label="Size"
          steps={SIZE_STEPS_M2}
          value={f.size}
          onChange={(size) => set({ size })}
          format={(v) => (v === 0 ? '0' : v >= 1000 ? `${v / 1000}k m²` : `${v} m²`)}
          counts={sizeCounts}
        />
      </Section>

      <Section title="Filter">
        <input
          type="search"
          value={f.query}
          onChange={(e) => set({ query: e.target.value })}
          placeholder="Address, town or landlord"
          className="w-full rounded-lg border border-ink-600 bg-ink-800 px-3 py-2 text-[15px] placeholder:text-muted/70 focus:border-accent focus:outline-none"
        />
        <Toggle checked={f.expansionOnly} onChange={(v) => set({ expansionOnly: v })}>
          Expansion mentioned
        </Toggle>
        <Toggle checked={f.industrialOnly} onChange={(v) => set({ industrialOnly: v })}>
          Industrial types only
        </Toggle>
        <Toggle checked={f.includeSamples} onChange={(v) => set({ includeSamples: v })}>
          Include synthetic examples
        </Toggle>
      </Section>

      <Section title="Other listings">
        <Toggle checked={f.showOthers} onChange={(v) => set({ showOthers: v })}>
          Show listings without power info
          {otherCount != null && <span className="ml-1 tabular-nums text-muted">({otherCount.toLocaleString('en-GB')})</span>}
        </Toggle>
        <p className="text-xs text-muted">
          Stored for completion and estimates. Not in the ranking; filters above don't apply.
        </p>
      </Section>

      <Section title="News signals">
        <Toggle checked={f.showNews} onChange={(v) => set({ showNews: v })}>
          Show closures, bankruptcies, layoffs
          {newsCount != null && <span className="ml-1 tabular-nums text-muted">({newsCount})</span>}
        </Toggle>
        <p className="text-xs text-muted">
          From the news (daily) and Bolagsverket's bankruptcy register (weekly). Leads where grid capacity may free up, not verified connections.
        </p>
      </Section>

      <Section title="Map colour">
        <div className="flex overflow-hidden rounded-lg border border-ink-600 text-sm" role="radiogroup" aria-label="Map colour">
          {(['priority', 'category'] as const).map((c) => (
            <button
              key={c}
              type="button"
              role="radio"
              aria-checked={f.colorBy === c}
              onClick={() => set({ colorBy: c })}
              className={`flex-1 px-3 py-1.5 font-medium ${f.colorBy === c ? 'bg-accent/15 text-accent' : 'text-muted hover:text-fg'}`}
            >
              {c === 'priority' ? 'Priority' : 'Category'}
            </button>
          ))}
        </div>
        <ul className="space-y-2 text-sm">
          {f.colorBy === 'category' &&
            (['available_now', 'needs_verification', 'below_threshold'] as const).map((c) => (
              <li key={c} className="flex items-center gap-3">
                <span className="h-3.5 w-3.5 rounded-full" style={{ background: css(CATEGORY[c].color) }} />
                {CATEGORY[c].label}
              </li>
            ))}
          {f.colorBy === 'priority' && <li className="text-muted">Colours as in Connection priority above.</li>}
          {f.showNews && (
            <li className="flex items-center gap-3">
              <span className="h-3.5 w-3.5 rounded-full border-2 border-[#f472b6] bg-[#f472b6]/25" />
              News signal
            </li>
          )}
          {f.showOthers && (
            <li className="flex items-center gap-3">
              <span className="flex w-3.5 justify-center">
                <span className="h-1.5 w-1.5 rounded-full bg-[#8c96a0]" />
              </span>
              No power information
            </li>
          )}
          <li className="flex items-center gap-3">
            <span className="h-3.5 w-3.5 rounded-full border-2" style={{ borderColor: css(ACCENT) }} />
            Expansion mentioned
          </li>
          <li className="flex items-center gap-3">
            <span className="flex w-3.5 justify-center">
              <span className="h-2 w-2 rounded-full bg-muted" />
            </span>
            Dot size = stated power
          </li>
        </ul>
      </Section>
    </aside>
  )
}

function Toggle({ checked, onChange, children }: { checked: boolean; onChange: (v: boolean) => void; children: ReactNode }) {
  return (
    <label className="flex cursor-pointer items-center gap-3 text-[15px]">
      <input
        type="checkbox"
        className="h-4 w-4 accent-[var(--color-accent)]"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {children}
    </label>
  )
}

function BoltIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-7 w-7 text-accent drop-shadow-[0_0_8px_rgba(0,224,255,0.6)]" aria-hidden>
      <path fill="currentColor" d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z" />
    </svg>
  )
}
