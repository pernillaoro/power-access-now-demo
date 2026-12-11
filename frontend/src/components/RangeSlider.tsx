import type { Range } from '../lib/sites'

interface Props {
  label: string
  steps: number[]
  value: Range
  onChange: (r: Range) => void
  format: (v: number) => string
  /** Sites per step interval (length steps.length - 1), drawn as bars above the slider. */
  counts: number[]
}

/**
 * A two-handle range slider that snaps to fixed steps, with a small bar chart of how
 * many sites fall in each interval (like a price filter in a web shop).
 */
export function RangeSlider({ label, steps, value: [lo, hi], onChange, format, counts }: Props) {
  const last = steps.length - 1
  const pct = (i: number) => (i / last) * 100
  const max = Math.max(1, ...counts)
  const text = (i: number) => (i === last ? `${format(steps[last])}+` : format(steps[i]))
  const full = lo === 0 && hi === last

  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between text-sm">
        <span className="font-medium tabular-nums">
          {full ? 'Any' : `${text(lo)} – ${hi === last ? 'max' : text(hi)}`}
        </span>
        {!full && (
          <button type="button" onClick={() => onChange([0, last])} className="text-xs text-accent hover:underline">
            Reset
          </button>
        )}
      </div>

      {/* Bars: one per interval, lit when inside the selection. */}
      <div className="flex h-10 items-end gap-[3px] px-2" aria-hidden>
        {counts.map((c, i) => {
          const inside = i >= lo && i < hi
          return (
            <div
              key={i}
              className={`flex-1 rounded-t-sm transition-colors ${inside ? 'bg-accent/70' : 'bg-ink-600'}`}
              style={{ height: c ? `${Math.max(12, (c / max) * 100)}%` : '3px' }}
              title={`${text(i)} – ${text(i + 1)}: ${c} site${c === 1 ? '' : 's'}`}
            />
          )
        })}
      </div>

      <div className="range-dual relative h-6 px-2">
        <div className="absolute inset-x-2 top-1/2 h-1 -translate-y-1/2 rounded-full bg-ink-600" />
        <div
          className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full bg-accent"
          style={{ left: `calc(0.5rem + (100% - 1rem) * ${pct(lo) / 100})`, right: `calc(0.5rem + (100% - 1rem) * ${1 - pct(hi) / 100})` }}
        />
        <input
          type="range"
          min={0}
          max={last}
          step={1}
          value={lo}
          aria-label={`${label}, minimum`}
          aria-valuetext={text(lo)}
          onChange={(e) => onChange([Math.min(Number(e.target.value), hi - 1), hi])}
        />
        <input
          type="range"
          min={0}
          max={last}
          step={1}
          value={hi}
          aria-label={`${label}, maximum`}
          aria-valuetext={hi === last ? 'no maximum' : text(hi)}
          onChange={(e) => onChange([lo, Math.max(Number(e.target.value), lo + 1)])}
        />
      </div>

      <div className="flex justify-between px-0.5 text-xs tabular-nums text-muted">
        <span>{text(0)}</span>
        <span>{text(Math.round(last / 2))}</span>
        <span>{text(last)}</span>
      </div>
    </div>
  )
}
