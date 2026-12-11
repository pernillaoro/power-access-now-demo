import { useEffect, useState } from 'react'
import { motion } from 'motion/react'
import { api, type AnySiteDetail, type DataTask, type Finding, type Site, type SiteCarbon } from '../lib/api'
import { css } from '../lib/colors'
import {
  ASSUMED_COS_PHI, ASSUMED_VOLTAGE_V, CATEGORY, PRIORITY, STATUS_TEXT, ampText, formatSize, kwText, powerFigures,
  priority, sitePlace, siteTitle,
} from '../lib/sites'

interface Props {
  site: Site
  rank: number | null
  onClose: () => void
}

const FINDING_LABEL: Record<Finding['kind'], string> = {
  available: 'Free today',
  connection: 'Connection',
  fuse: 'Fuse / current',
  expansion: 'Expansion',
  unspecified: 'Capacity, no figure',
  term: 'Power term',
  solar: 'Solar',
  charger: 'Charger',
  submeter: 'Submetering',
}

const date = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
const formatDate = (d: string | null) => (d ? date.format(new Date(d.length === 10 ? `${d}T00:00:00Z` : d)) : '–')

export function SiteCard({ site: s, rank, onClose }: Props) {
  const [detail, setDetail] = useState<AnySiteDetail | null>(null)
  const findings = detail?.id === s.id ? detail.findings : null

  useEffect(() => {
    const ctrl = new AbortController()
    api.site(s.id, ctrl.signal).then(setDetail).catch(() => {})
    return () => ctrl.abort()
  }, [s.id])

  const p = s.power
  const cat = CATEGORY[p.category]
  return (
    <motion.div
      key={s.id}
      initial={{ opacity: 0, y: -8 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-xl border border-ink-600 bg-ink-800 p-5 shadow-[0_0_0_1px_rgba(0,224,255,0.15),0_12px_32px_rgba(0,0,0,0.5)]"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-xl font-semibold leading-tight">{siteTitle(s)}</h3>
          <p className="mt-0.5 text-sm text-muted">
            {sitePlace(s)}
            {rank != null && <> · Rank {rank}</>}
          </p>
          {s.geo_precision && (
            <p className="mt-0.5 text-xs text-amber-300/80">{PRECISION[s.geo_precision] ?? 'Approximate location'}</p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md px-2 py-1 text-muted hover:bg-ink-700 hover:text-fg"
          aria-label="Close details"
        >
          ✕
        </button>
      </div>

      <span
        className="mt-3 inline-block rounded-full px-2.5 py-0.5 text-xs font-medium"
        style={{ background: css(cat.color, 0.15), color: css(cat.color) }}
      >
        {cat.label}
      </span>
      <span
        className="ml-2 inline-block rounded-full px-2.5 py-0.5 text-xs font-medium"
        style={{ background: css(PRIORITY[priority(s)].color, 0.15), color: css(PRIORITY[priority(s)].color) }}
        title={PRIORITY[priority(s)].range}
      >
        {PRIORITY[priority(s)].label}
      </span>
      {s.is_sample && <span className="ml-2 text-xs text-amber-300/90">synthetic example</span>}

      {/* Power: the same two figures for every site */}
      <PowerFiguresBlock site={s} color={css(cat.color)} />
      {p.available_kw != null && <Blocks today={p.blocks_today ?? 0} potential={p.expansion_blocks} />}
      {p.verified_kw != null && (
        <p className="mt-2 text-sm">
          <span className="font-medium text-accent">Verified: {kwText(p.verified_kw)}</span>
        </p>
      )}

      <DataToDo site={s} />

      {p.expansion_mentioned && (
        <div className="mt-4 rounded-lg border border-accent/30 bg-accent/5 px-3 py-2.5 text-sm">
          <div className="font-medium text-accent">Expansion mentioned</div>
          <p className="mt-1 text-fg/90">
            {p.expansion_potential_kw != null
              ? `${p.expansion_mode === 'by' ? 'Increase to' : 'Up to'} ${kwText(p.expansion_potential_kw)} in total` +
                (p.expansion_blocks != null ? ` (${p.expansion_blocks} blocks)` : '')
              : 'No amount given'}
            {p.expansion_timing && ` · ${p.expansion_timing}`}
          </p>
          {p.expansion_conditions && <p className="mt-1 text-muted">{p.expansion_conditions}</p>}
        </div>
      )}

      <dl className="mt-5 grid grid-cols-2 gap-x-4 gap-y-3 text-[15px]">
        <Stat label="Size" value={formatSize(s)} />
        <Stat label="Deal" value={s.deal_type === 'unknown' ? '–' : s.deal_type === 'both' ? 'Rent or sale' : capital(s.deal_type)} />
        {s.landlord && <Stat label="Landlord" value={s.landlord} />}
        {s.published_on && <Stat label="Published" value={formatDate(s.published_on)} />}
      </dl>
      <Carbon zone={s.grid_zone} carbon={s.carbon} />
      {s.property_types.length > 0 && <p className="mt-3 text-sm text-muted">{s.property_types.join(' · ')}</p>}

      {(s.summary || s.note) && (
        <div className="mt-4 space-y-1 text-sm">
          {s.summary && <p>{s.summary}</p>}
          {s.note && <p className="text-muted">Assessment: {s.note}</p>}
        </div>
      )}

      <div className="mt-5">
        <div className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-muted">
          {s.url?.startsWith('http') ? 'From the listing' : "From the team's sheet"}
        </div>
        {p.evidence_sentence && (
          <blockquote className="border-l-2 border-accent/60 pl-3 text-sm italic leading-relaxed text-fg/90">
            {p.evidence_sentence}
          </blockquote>
        )}
        {findings && findings.length > 1 && <AllStatements findings={findings} />}
      </div>

      {s.url && !s.url.startsWith('http') && (
        <p className="mt-5 text-sm text-muted">
          From the team's {s.sources.map(capital).join(' / ')} sheet. The listing link wasn't kept: search the address on{' '}
          {s.sources.map(capital).join(' / ')}.
        </p>
      )}
      {s.url?.startsWith('http') && !s.is_sample && (
        <a
          href={s.url}
          target="_blank"
          rel="noreferrer"
          className="mt-5 inline-flex items-center gap-1.5 rounded-lg border border-accent/60 px-3 py-1.5 text-sm font-medium text-accent hover:bg-accent/10"
        >
          Open listing ↗
        </a>
      )}
    </motion.div>
  )
}

/**
 * The same block on every card: power (kW) and current (A at 400 V), the status, and the
 * conversion from the stated figure to the other one, with the assumption.
 */
function PowerFiguresBlock({ site, color }: { site: Site; color: string }) {
  const f = powerFigures(site)
  const prio = PRIORITY[priority(site)]
  if (!f) {
    return (
      <div className="mt-4 rounded-lg border border-ink-600 bg-ink-900/60 px-4 py-3 text-sm">
        <div className="grid grid-cols-2 gap-4">
          <Figure label="Power" value="–" color={color} />
          <Figure label={`Current · ${ASSUMED_VOLTAGE_V} V`} value="–" color={color} />
        </div>
        <p className="mt-2 text-muted">No size given, so no priority. Ask for the main fuse or the subscribed kW.</p>
      </div>
    )
  }
  const formula =
    f.stated === 'amps'
      ? `√3 × ${ASSUMED_VOLTAGE_V} V × ${ampText(f.amps)} × ${ASSUMED_COS_PHI} = ${kwText(f.kw)}`
      : `${kwText(f.kw)} ÷ (√3 × ${ASSUMED_VOLTAGE_V} V × ${ASSUMED_COS_PHI}) = ${ampText(f.amps)}`
  return (
    <div className="mt-4 rounded-lg border border-ink-600 bg-ink-900/60 px-4 py-3 text-sm">
      <div className="grid grid-cols-2 gap-4">
        <Figure label="Power" value={f.kwLabel} color={color} />
        <Figure label={`Current · ${ASSUMED_VOLTAGE_V} V`} value={f.ampLabel} color={color} />
      </div>
      <p className="mt-2 text-fg/90">{STATUS_TEXT[f.status]}</p>
      <p className="mt-0.5 text-xs font-medium" style={{ color: css(prio.color) }}>
        {prio.label} · {prio.range}
      </p>
      <p className="mt-2 font-mono text-[12.5px] text-fg/80">{formula}</p>
      <p className="mt-1 text-xs text-amber-300/90">
        The listing states the {f.stated === 'amps' ? 'current' : 'power'}; ≈ marks the converted figure, assuming{' '}
        {ASSUMED_VOLTAGE_V} V and cos φ {ASSUMED_COS_PHI} (no voltage is given).
      </p>
    </div>
  )
}

function Figure({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <div>
      <div className="text-xs uppercase tracking-[0.12em] text-muted">{label}</div>
      <div className="whitespace-nowrap text-xl font-semibold tabular-nums" style={{ color }}>
        {value}
      </div>
    </div>
  )
}

const TASK_TEXT: Record<DataTask, string> = {
  verify: 'Verify with the owner or grid operator',
  complete: 'Complete missing fields',
  extrapolate: 'Estimate power (no figure)',
}
const FIELD_TEXT: Record<string, string> = {
  coordinates: 'exact location', address: 'street address', town: 'town', size: 'size',
  published: 'publication date', power_figure: 'power figure',
}

const ZONE_TEXT: Record<string, string> = {
  'SE-SE1': 'SE1 (Luleå)', 'SE-SE2': 'SE2 (Sundsvall)', 'SE-SE3': 'SE3 (Stockholm)', 'SE-SE4': 'SE4 (Malmö)',
}
// Spec §5.1 class colours.
const CLASS_COLOR: Record<string, string> = { A: '#1a9850', B: '#91cf60', C: '#fee08b', D: '#fc8d59', E: '#d73027' }

/** Carbon intensity indicator, on every card: class + value of the site's bidding zone, or why
 * there is none yet (zone not measured yet; site not placed, so no zone). */
function Carbon({ zone, carbon: c }: { zone: string | null; carbon: SiteCarbon | null }) {
  const value = c ? (c.avg_long_term ?? c.avg_24h ?? c.latest) : null
  const basis = c?.avg_long_term != null ? 'yearly average' : c?.avg_24h != null ? '24 h average' : 'latest'
  const color = c?.ci_class ? CLASS_COLOR[c.ci_class] : undefined
  const zoneText = zone ? (ZONE_TEXT[zone] ?? zone) : null
  return (
    <div className="mt-4 rounded-lg border border-ink-600 bg-ink-900/60 px-3 py-2.5 text-sm" data-testid="carbon">
      <div className="flex items-center gap-3">
        <span
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md font-semibold text-ink-900"
          style={{ background: color ?? '#4b5563' }}
          title="Carbon intensity class: A < 50, B < 150, C < 300, D < 500, E ≥ 500 gCO₂e/kWh"
        >
          {c?.ci_class ?? '–'}
        </span>
        <div className="min-w-0">
          <div className="text-xs uppercase tracking-wide text-muted">Grid carbon intensity</div>
          <div className="text-fg">
            {value != null ? (
              <>
                <span className="font-semibold">{Math.round(value)} gCO₂e/kWh</span>
                <span className="text-muted"> · {basis} · {zoneText}</span>
              </>
            ) : zoneText ? (
              <span className="text-muted">{zoneText} · not measured yet</span>
            ) : (
              <span className="text-muted">Unknown: site not placed on the map yet</span>
            )}
          </div>
        </div>
      </div>
      {c && value != null && (
        <p className="mt-2 leading-relaxed text-fg/80">
          {c.text_en}
          {c.stale && <span className="text-amber-300/90"> (last update failed; older figures)</span>}
        </p>
      )}
    </div>
  )
}

/** The data work this site still needs (backend app/power/todo.py). */
function DataToDo({ site }: { site: Pick<Site, 'todo' | 'missing' | 'todo_note' | 'power_flags'> }) {
  if (site.todo.length === 0 && site.power_flags.length === 0) return null
  const missing = site.missing.filter((m) => m !== 'published' || site.todo.length > 0)
  return (
    <div className="mt-4 rounded-lg border border-amber-300/30 bg-amber-300/5 px-3 py-2.5 text-sm">
      <div className="font-medium text-amber-200">Data to do</div>
      {site.todo.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-fg/90">
          {site.todo.map((t) => (
            <li key={t}>· {TASK_TEXT[t]}</li>
          ))}
        </ul>
      )}
      {site.todo_note && <p className="mt-1 text-muted">{site.todo_note}</p>}
      {missing.length > 0 && <p className="mt-1 text-muted">Missing: {missing.map((m) => FIELD_TEXT[m] ?? m).join(', ')}</p>}
      {site.power_flags.length > 0 && <p className="mt-1 text-muted">Sheet flags: {site.power_flags.join(', ')}</p>}
    </div>
  )
}

/** A stored listing with no power information: what we know, and what's still to do. */
export function OtherSiteCard({ site: s, onClose }: { site: AnySiteDetail; onClose: () => void }) {
  return (
    <motion.div
      key={s.id}
      initial={{ opacity: 0, y: -8 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-xl border border-ink-600 bg-ink-800 p-5 shadow-[0_12px_32px_rgba(0,0,0,0.5)]"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-xl font-semibold leading-tight">{s.address || 'Address not given'}</h3>
          <p className="mt-0.5 text-sm text-muted">{s.area_name || s.city || '–'}</p>
          {s.geo_precision && (
            <p className="mt-0.5 text-xs text-amber-300/80">{PRECISION[s.geo_precision] ?? 'Approximate location'}</p>
          )}
        </div>
        <button type="button" onClick={onClose} className="rounded-md px-2 py-1 text-muted hover:bg-ink-700 hover:text-fg"
          aria-label="Close details">
          ✕
        </button>
      </div>
      <span className="mt-3 inline-block rounded-full bg-ink-600 px-2.5 py-0.5 text-xs font-medium text-muted">
        No power information in the listing
      </span>
      <DataToDo site={s} />
      <dl className="mt-5 grid grid-cols-2 gap-x-4 gap-y-3 text-[15px]">
        <Stat label="Size" value={formatSize(s as Site)} />
        <Stat label="Deal" value={s.deal_type === 'unknown' ? '–' : s.deal_type === 'both' ? 'Rent or sale' : capital(s.deal_type)} />
        {s.landlord && <Stat label="Landlord" value={s.landlord} />}
        {s.published_on && <Stat label="Published" value={formatDate(s.published_on)} />}
      </dl>
      <Carbon zone={s.grid_zone} carbon={s.carbon} />
      {s.property_types.length > 0 && <p className="mt-3 text-sm text-muted">{s.property_types.join(' · ')}</p>}
      <p className="mt-4 text-sm text-muted">
        {s.listings.length} listing{s.listings.length === 1 ? '' : 's'}: {s.sources.map(capital).join(', ')}
      </p>
      {s.url?.startsWith('http') && (
        <a href={s.url} target="_blank" rel="noreferrer"
          className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-accent/60 px-3 py-1.5 text-sm font-medium text-accent hover:bg-accent/10">
          Open listing ↗
        </a>
      )}
    </motion.div>
  )
}

/** One square per full 100 kW block today; outlined squares for blocks after expansion. */
function Blocks({ today, potential }: { today: number; potential: number | null }) {
  const MAX = 60
  const total = Math.max(today, potential ?? 0)
  const shown = Math.min(total, MAX)
  return (
    <div className="mt-3">
      <div className="flex flex-wrap gap-1" aria-label={`${today} blocks of 100 kW today`}>
        {Array.from({ length: shown }, (_, i) => (
          <span
            key={i}
            className={`h-3.5 w-3.5 rounded-[3px] ${i < today ? 'bg-emerald-400' : 'border border-accent/70'}`}
          />
        ))}
        {total > MAX && <span className="ml-1 text-xs text-muted">+{total - MAX}</span>}
      </div>
      <p className="mt-1.5 text-sm text-muted">
        <span className="font-semibold text-fg">{today}</span> × 100 kW blocks today
        {potential != null && potential > today && <>, {potential} after expansion</>}
      </p>
    </div>
  )
}

function AllStatements({ findings }: { findings: Finding[] }) {
  const unique = findings.filter((f, i) => findings.findIndex((g) => g.kind === f.kind && g.sentence === f.sentence) === i)
  return (
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer text-muted hover:text-fg">All power statements ({unique.length})</summary>
      <ul className="mt-2 space-y-2">
        {unique.map((f, i) => (
          <li key={i} className="leading-relaxed">
            <span className="mr-2 text-xs font-medium uppercase tracking-wide text-accent">
              {FINDING_LABEL[f.kind]}
              {f.value != null && ` ${f.value.toLocaleString('en-GB')} ${f.unit ?? ''}`}
            </span>
            <span className="text-fg/80">{f.sentence}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="truncate font-semibold tabular-nums" title={value}>
        {value}
      </dd>
    </div>
  )
}

const PRECISION: Record<string, string> = {
  address: 'Location from the address (OpenStreetMap)',
  street: 'Approximate location: the street, not the building',
  area: 'Approximate location: the town or area only',
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
