// Typed client for the EnergyAds sites API (see README "Sites by available power").
import type { FeatureCollection } from 'geojson'

export const API_URL = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')

export class ApiError extends Error {}

async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, { signal })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(`Can't reach the API${API_URL ? ` at ${API_URL}` : ''}.`)
  }
  if (!res.ok) throw new ApiError(`The API answered ${res.status} for ${path}.`)
  return res.json() as Promise<T>
}

// ---- Sites by available power (/api/sites/*) ---------------------------------
export type SiteCategory = 'available_now' | 'below_threshold' | 'needs_verification' | 'excluded'

export interface SitePower {
  category: SiteCategory
  available_kw: number | null
  /** 'listing' = stated as free today; otherwise the team counted a vacant unit's installed connection */
  available_basis: 'listing' | 'installed_connection' | 'fuse_at_400v' | null
  blocks_today: number | null
  connection_kw: number | null
  fuse_amps: number | null
  expansion_mentioned: boolean
  expansion_mode: 'to' | 'by' | null
  expansion_potential_kw: number | null
  expansion_blocks: number | null
  expansion_timing: string | null
  expansion_conditions: string | null
  evidence_sentence: string | null
  verified_kw: number | null
}

export interface Site {
  id: number
  address: string | null
  city: string | null
  lat: number
  lon: number
  /** null = coordinates from the listing; 'address' | 'street' | 'area' = looked up from the address */
  geo_precision: string | null
  sources: string[]
  property_types: string[]
  is_industrial: boolean
  deal_type: string
  size_min_m2: number | null
  size_max_m2: number | null
  area_name: string | null
  landlord: string | null
  published_on: string | null
  summary: string | null
  note: string | null
  url: string | null
  is_sample: boolean
  power: SitePower
  /** Flags from the team's master sheet, e.g. transformer, HV, datacenter */
  power_flags: string[]
  /** Data work still needed (backend app/power/todo.py) */
  todo: DataTask[]
  /** Empty fields: coordinates, address, town, size, published, power_figure */
  missing: string[]
  /** Why the site needs verifying */
  todo_note: string | null
  /** Electricity Maps bidding zone, e.g. 'SE-SE3' */
  grid_zone: string | null
  /** Grid carbon intensity of the zone; null unless the Electricity Maps plan allows public display */
  carbon: SiteCarbon | null
}

export interface SiteCarbon {
  zone_name: string
  source: string | null
  ci_class: 'A' | 'B' | 'C' | 'D' | 'E' | null
  latest: number | null
  avg_24h: number | null
  avg_long_term: number | null
  is_estimated: boolean | null
  stale: boolean
  updated: string | null
  text_en: string
  text_sv: string
}

export type DataTask = 'verify' | 'complete' | 'extrapolate'

type SitesGeoJSON = FeatureCollection<{ type: 'Point'; coordinates: [number, number] }, Site>

export interface Finding {
  kind: 'available' | 'connection' | 'fuse' | 'expansion' | 'unspecified' | 'term' | 'solar' | 'charger' | 'submeter'
  value: number | null
  unit: string | null
  value_kw: number | null
  expansion_mode: 'to' | 'by' | null
  sentence: string
  listing_url: string
}

export interface ListingRef {
  source: string
  url: string
  first_seen: string
  last_seen: string
  published_on: string | null
  landlord: string | null
}

export interface SiteDetail extends Site {
  listings: ListingRef[]
  findings: Finding[]
}

export interface SiteStats {
  sites: number
  by_category: Record<SiteCategory, number>
  expansion_mentioned: number
  listings: number
  last_seen: string | null
  /** All stored sites, with or without a power signal */
  stored_sites: number
  todo: Record<DataTask, number>
}

/** A stored site with no power information: just enough to draw it. */
export interface OtherPoint {
  id: number
  lon: number
  lat: number
  m2: number | null
  label: string
}

/** A news signal: a place where a large electricity user is closing or cutting back
 * (backend app/news). A lead, not a verified connection. */
export interface NewsSignal {
  id: number
  name: string
  place: string
  lat: number | null
  lon: number | null
  grid_zone: string | null
  kind: string | null
  what: string | null
  power_text: string | null
  power_short: string | null
  amps: number | null
  mw: number | null
  power_words: boolean
  heavy: boolean
  area_text: string | null
  area_m2: number | null
  availability: string
  status: string | null
  actor: string | null
  event_date: string | null
  source_name: string | null
  source_url: string | null
  sources: string[]
  score: number
  level: 'High' | 'Medium' | 'Low'
  site_id: number | null
  review: 'new' | 'checked' | 'rejected'
  flags: string[] | null
  /** news | bolagsverket (bankruptcy register); null = news */
  origin: string | null
  org_number: string | null
  /** Registry signals: the evidence and the next step */
  note: string | null
  first_seen: string
  last_seen: string
}

/** Detail of any stored site; power is null for sites without a power signal. */
export type AnySiteDetail = Omit<SiteDetail, 'power'> & { power: SitePower | null }

export const api = {
  /** Every site with coordinates and a power signal (excluded ones left out). */
  sites: async (includeSamples: boolean, signal?: AbortSignal): Promise<Site[]> => {
    const fc = await getJSON<SitesGeoJSON>(`/api/sites/geojson?include_sample=${includeSamples}`, signal)
    return fc.features.map((f) => f.properties).filter((s) => s.power.category !== 'excluded')
  },
  site: (id: number, signal?: AbortSignal) => getJSON<AnySiteDetail>(`/api/sites/${id}`, signal),
  otherPoints: async (signal?: AbortSignal): Promise<OtherPoint[]> => {
    const r = await getJSON<{ items: [number, number, number, number | null, string][] }>('/api/sites/other-points', signal)
    return r.items.map(([id, lon, lat, m2, label]) => ({ id, lon, lat, m2, label }))
  },
  newsSignals: (signal?: AbortSignal) => getJSON<NewsSignal[]>('/api/news-signals', signal),
  stats: (signal?: AbortSignal) => getJSON<SiteStats>('/api/sites/stats', signal),
}
