// Display helpers for sites ranked by available power.
import type { Site, SiteCategory } from './api'
import type { RGB } from './colors'

// Kept away from the viridis district scale (purple → green → yellow).
export const CATEGORY: Record<SiteCategory, { label: string; color: RGB }> = {
  available_now: { label: 'Available now (≥ 100 kW)', color: [74, 222, 128] },
  needs_verification: { label: 'Needs verification', color: [244, 114, 182] },
  below_threshold: { label: 'Below 100 kW', color: [148, 163, 184] },
  excluded: { label: 'Excluded', color: [80, 88, 98] },
}

const num = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 })

export const formatKw = (kw: number) => (kw >= 1000 ? `${num.format(kw / 1000)} MW` : `${num.format(kw)} kW`)

export function formatSize(s: Site): string {
  const { size_min_m2: lo, size_max_m2: hi } = s
  if (lo == null && hi == null) return '–'
  const f = (n: number) => Math.round(n).toLocaleString('en-GB')
  return lo != null && hi != null && lo !== hi ? `${f(lo)}–${f(hi)} m²` : `${f((lo ?? hi)!)} m²`
}

/**
 * Rough size of the stated power in kW, only for sorting and dot size:
 * available kW, else connection kW, else the fuse at 400 V three-phase (≈ 0.69 kW per A).
 */
export function powerScale(s: Site): number {
  const p = s.power
  return p.available_kw ?? p.connection_kw ?? (p.fuse_amps != null ? p.fuse_amps * 0.69 : 0)
}

const ORDER: SiteCategory[] = ['available_now', 'below_threshold', 'needs_verification', 'excluded']

/** Ranking order: category first (as in the brief), then the stated power. */
export const sortSites = (sites: Site[]) =>
  [...sites].sort(
    (a, b) => ORDER.indexOf(a.power.category) - ORDER.indexOf(b.power.category) || powerScale(b) - powerScale(a),
  )

export function siteTitle(s: Site): string {
  return s.address ?? s.area_name ?? s.city ?? `Site ${s.id}`
}

export function sitePlace(s: Site): string {
  return s.area_name ?? s.city ?? ''
}

// ---- Connection size priority ------------------------------------------------------
// Rule: docs/Connection size prioritisation rule amperes vs kW MW.docx
// Step 1: normalise every size to kW. Step 2: prioritise on that kW value only, so a
// connection gets the same priority whether the listing gives A, kW or MW.

/** Assumed when a listing gives amperes: low voltage, shown wherever it is used. */
export const ASSUMED_VOLTAGE_V = 400
export const ASSUMED_COS_PHI = 0.95

/** Placeholder thresholds from the rule; set them to the agreed values. Both sit between
 *  standard fuse sizes (50 kW: 63 A ≈ 41 kW / 80 A ≈ 53 kW; 500 kW: 630 A ≈ 415 kW /
 *  800 A ≈ 526 kW), so no fuse changes priority because of rounding or cos φ. */
export const PRIORITY_1_MIN_KW = 500
export const PRIORITY_2_MIN_KW = 50

/** P = √3 × U × I × cos φ, in kW. */
export const ampsToKw = (amps: number, volts = ASSUMED_VOLTAGE_V, cosPhi = ASSUMED_COS_PHI) =>
  (Math.sqrt(3) * volts * amps * cosPhi) / 1000

export const kwToAmps = (kw: number, volts = ASSUMED_VOLTAGE_V, cosPhi = ASSUMED_COS_PHI) =>
  (kw * 1000) / (Math.sqrt(3) * volts * cosPhi)

export interface NormalisedPower {
  kw: number
  /** Which stated figure it comes from. */
  from: 'available' | 'connection' | 'fuse'
  /** The amperes, when converted from a fuse rating (so the assumption can be shown). */
  amps: number | null
}

/** Step 1: one kW figure per site (free today, else connection, else fuse converted). */
export function normalisedKw(s: Site): NormalisedPower | null {
  const p = s.power
  if (p.available_kw != null) {
    if (p.available_basis === 'fuse_at_400v' && p.fuse_amps != null) return { kw: p.available_kw, from: 'fuse', amps: p.fuse_amps }
    if (p.available_basis === 'installed_connection') return { kw: p.available_kw, from: 'connection', amps: null }
    return { kw: p.available_kw, from: 'available', amps: null }
  }
  if (p.connection_kw != null) return { kw: p.connection_kw, from: 'connection', amps: null }
  if (p.fuse_amps != null) return { kw: ampsToKw(p.fuse_amps), from: 'fuse', amps: p.fuse_amps }
  return null
}

export type Priority = 'p1' | 'p2' | 'p3' | 'none'

const amps = (kw: number) => Math.round(kwToAmps(kw)).toLocaleString('en-GB')

export const PRIORITIES: { key: Priority; label: string; range: string; color: RGB }[] = [
  { key: 'p1', label: 'Priority 1', range: `≥ ${PRIORITY_1_MIN_KW} kW (≥ ${amps(PRIORITY_1_MIN_KW)} A)`, color: [240, 249, 33] },
  { key: 'p2', label: 'Priority 2', range: `${PRIORITY_2_MIN_KW}–${PRIORITY_1_MIN_KW} kW (${amps(PRIORITY_2_MIN_KW)}–${amps(PRIORITY_1_MIN_KW)} A)`, color: [248, 149, 64] },
  { key: 'p3', label: 'Priority 3', range: `< ${PRIORITY_2_MIN_KW} kW (< ${amps(PRIORITY_2_MIN_KW)} A)`, color: [150, 40, 175] },
  { key: 'none', label: 'No figure', range: 'power mentioned, no size given', color: [100, 110, 122] },
]

export const PRIORITY: Record<Priority, (typeof PRIORITIES)[number]> = Object.fromEntries(
  PRIORITIES.map((b) => [b.key, b]),
) as never

/** Step 2: priority from the normalised kW only. */
export function priority(s: Site): Priority {
  const n = normalisedKw(s)
  if (!n) return 'none'
  return n.kw >= PRIORITY_1_MIN_KW ? 'p1' : n.kw >= PRIORITY_2_MIN_KW ? 'p2' : 'p3'
}

// ---- Uniform power figures (cards, list rows, tooltips) -------------------------------
// Every site shows the same two figures: power in kW (the rule's common unit) and current
// in A at 400 V. The one the listing states is shown as written; the other is converted
// with P = √3 × U × I × cos φ (400 V, cos φ 0.95) and marked "≈".

export const kwText = (kw: number) => `${Math.round(kw).toLocaleString('en-GB')} kW`
export const ampText = (a: number) => `${Math.round(a).toLocaleString('en-GB')} A`

export type PowerStatus = 'free_stated' | 'free_team' | 'connection'

export interface PowerFigures {
  kw: number
  amps: number
  /** Which figure the listing gives; the other is converted. */
  stated: 'kw' | 'amps'
  status: PowerStatus
  /** "527 kW" or "≈ 527 kW" */
  kwLabel: string
  /** "800 A" or "≈ 836 A" */
  ampLabel: string
}

export const STATUS_TEXT: Record<PowerStatus, string> = {
  free_stated: 'Free today · stated in the listing',
  free_team: "Free today · vacant unit's installed connection (team's judgement)",
  connection: 'Connection size · free capacity not confirmed',
}

export function powerFigures(s: Site): PowerFigures | null {
  const n = normalisedKw(s)
  if (!n) return null
  const stated = n.from === 'fuse' ? 'amps' : 'kw'
  const amps = stated === 'amps' ? n.amps! : kwToAmps(n.kw)
  const p = s.power
  const status: PowerStatus =
    p.available_kw == null ? 'connection' : p.available_basis && p.available_basis !== 'listing' ? 'free_team' : 'free_stated'
  return {
    kw: n.kw,
    amps,
    stated,
    status,
    kwLabel: `${stated === 'kw' ? '' : '≈ '}${kwText(n.kw)}`,
    ampLabel: `${stated === 'amps' ? '' : '≈ '}${ampText(amps)}`,
  }
}

export const ASSUMPTION = `${ASSUMED_VOLTAGE_V} V, cos φ ${ASSUMED_COS_PHI}`

export type ColorBy = 'priority' | 'category'

/** The colour of a site's dot under the chosen colouring. */
export const siteColor = (s: Site, by: ColorBy): RGB =>
  by === 'priority' ? PRIORITY[priority(s)].color : CATEGORY[s.power.category].color

// ---- Range filters (power and size) --------------------------------------------------
// Sliders move between fixed steps, like a price filter. A range is [lo, hi] step indices;
// the last index means "and above".
export type Range = [number, number]

export const POWER_STEPS_KW = [0, 100, 250, 500, 1000, 2500, 5000, 10000, 50000]
export const SIZE_STEPS_M2 = [0, 500, 1000, 2500, 5000, 10000, 25000, 50000, 100000]

export const fullRange = (steps: number[]): Range => [0, steps.length - 1]
export const isFullRange = (r: Range, steps: number[]) => r[0] === 0 && r[1] === steps.length - 1

/** Is a value inside the selected steps? (The top step is open-ended.) */
export function inRange(v: number, r: Range, steps: number[]): boolean {
  return v >= steps[r[0]] && (r[1] === steps.length - 1 || v <= steps[r[1]])
}

/** The site's power on the slider: its normalised kW (fuse converted at 400 V, cos φ 0.95). */
export function powerMatches(s: Site, r: Range): boolean {
  if (isFullRange(r, POWER_STEPS_KW)) return true
  const n = normalisedKw(s)
  return n != null && inRange(n.kw, r, POWER_STEPS_KW)
}

/** A site offering 2,000–5,600 m² matches if any of that overlaps the selection. */
export function sizeMatches(s: Site, r: Range): boolean {
  if (isFullRange(r, SIZE_STEPS_M2)) return true
  const lo = s.size_min_m2 ?? s.size_max_m2
  const hi = s.size_max_m2 ?? s.size_min_m2
  if (lo == null || hi == null) return false
  const top = r[1] === SIZE_STEPS_M2.length - 1 ? Infinity : SIZE_STEPS_M2[r[1]]
  return hi >= SIZE_STEPS_M2[r[0]] && lo <= top
}

/** Sites per step interval, for the bar chart over a slider (interval i = steps[i]..steps[i+1]). */
export function histogram(values: number[], steps: number[]): number[] {
  const bins = new Array(steps.length - 1).fill(0)
  for (const v of values) {
    let i = steps.length - 2
    while (i > 0 && v < steps[i]) i--
    bins[i]++
  }
  return bins
}

// ---- Views and filters ------------------------------------------------------------
export type View = 'ranking' | 'verify' | 'all'

export interface Filters {
  view: View
  expansionOnly: boolean
  industrialOnly: boolean
  includeSamples: boolean
  query: string
  /** Priorities to show; empty = all. */
  priorities: Priority[]
  power: Range
  size: Range
  colorBy: ColorBy
  /** Also draw stored listings with no power information (grey dots). */
  showOthers: boolean
  /** Draw news signals (closures, bankruptcies, layoffs) as pink rings. */
  showNews: boolean
}

export const DEFAULT_FILTERS: Filters = {
  view: 'ranking',
  expansionOnly: false,
  industrialOnly: false,
  includeSamples: false,
  query: '',
  priorities: [],
  power: fullRange(POWER_STEPS_KW),
  size: fullRange(SIZE_STEPS_M2),
  colorBy: 'priority',
  showOthers: false,
  showNews: true,
}

export interface RankedSite {
  site: Site
  /** Position in the main ranking (≥ 1 block, exact kW), else null. */
  rank: number | null
}

const fold = (s: string) => s.normalize('NFKD').replace(/\p{Diacritic}/gu, '').toLowerCase()

/** Sites matching the filters other than the view (used for the view counts). */
export function baseFilter(sites: Site[], f: Filters): Site[] {
  const q = fold(f.query.trim())
  return sites.filter(
    (s) =>
      (!f.expansionOnly || s.power.expansion_mentioned) &&
      (!f.industrialOnly || s.is_industrial) &&
      (f.priorities.length === 0 || f.priorities.includes(priority(s))) &&
      powerMatches(s, f.power) &&
      sizeMatches(s, f.size) &&
      (!q || fold([s.address, s.city, s.area_name, s.landlord].filter(Boolean).join(' ')).includes(q)),
  )
}

/** The main ranking: at least one full 100 kW block today, highest exact kW first (790 above 710). */
export function ranking(sites: Site[]): Site[] {
  return sites
    .filter((s) => s.power.category === 'available_now' && (s.power.blocks_today ?? 0) >= 1)
    .sort((a, b) => (b.power.available_kw ?? 0) - (a.power.available_kw ?? 0))
}

export function applyView(sites: Site[], view: View): RankedSite[] {
  const ranked = ranking(sites)
  const rankOf = new Map(ranked.map((s, i) => [s.id, i + 1]))
  const list =
    view === 'ranking'
      ? ranked
      : view === 'verify'
        ? sortSites(sites.filter((s) => s.power.category === 'needs_verification'))
        : sortSites(sites)
  return list.map((site) => ({ site, rank: rankOf.get(site.id) ?? null }))
}

/** Sites per priority, for the filter (counted before the priority filter itself). */
export function priorityCounts(sites: Site[]): Record<Priority, number> {
  const c = { p1: 0, p2: 0, p3: 0, none: 0 }
  for (const s of sites) c[priority(s)]++
  return c
}

export function viewCounts(sites: Site[]): Record<View, number> {
  return {
    ranking: ranking(sites).length,
    verify: sites.filter((s) => s.power.category === 'needs_verification').length,
    all: sites.length,
  }
}
