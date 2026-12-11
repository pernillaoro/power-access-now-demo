import type { NewsSignal } from '../lib/api'
import { availabilityText } from '../lib/news'

const LEVEL_COLOR: Record<NewsSignal['level'], string> = { High: '#22c55e', Medium: '#eab308', Low: '#9aa7b4' }
const ZONE: Record<string, string> = {
  'SE-SE1': 'SE1 (Luleå)', 'SE-SE2': 'SE2 (Sundsvall)', 'SE-SE3': 'SE3 (Stockholm)', 'SE-SE4': 'SE4 (Malmö)',
}


const host = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

/** A news signal: what happened where, why it may free grid capacity, and the sources. */
export function NewsCard({ signal: n, onClose }: { signal: NewsSignal; onClose: () => void }) {
  const registry = n.origin === 'bolagsverket'
  const figures = [
    n.mw != null && `${n.mw.toLocaleString('en-GB')} MW stated`,
    n.amps != null && `${n.amps.toLocaleString('en-GB')} A stated`,
    n.area_m2 != null && `${n.area_m2.toLocaleString('en-GB')} m²`,
  ].filter(Boolean) as string[]
  return (
    <article className="rounded-xl border border-[#f472b6]/40 bg-ink-800 p-5 shadow-lg" data-testid="news-card">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-xs font-medium uppercase tracking-wide text-[#f472b6]">
            {registry ? 'Bankruptcy register' : 'News signal'} · lead, not verified
          </div>
          <h2 className="mt-1 text-lg font-semibold leading-snug">{n.name}</h2>
          <p className="text-sm text-muted">
            {n.place}
            {n.grid_zone && ` · ${ZONE[n.grid_zone] ?? n.grid_zone}`}
            {n.lat == null && ' · not placed on the map'}
          </p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="text-muted hover:text-fg">
          ✕
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs font-medium">
        <span className="rounded-full px-2.5 py-0.5 text-ink-900" style={{ background: LEVEL_COLOR[n.level] }}>
          {n.level} · {n.score}/100
        </span>
        <span className="rounded-full bg-ink-600 px-2.5 py-0.5">{availabilityText(n.availability)}</span>
        {n.heavy && <span className="rounded-full bg-ink-600 px-2.5 py-0.5">Heavy industry</span>}
        {n.review === 'checked' && <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-emerald-300">Checked</span>}
      </div>

      {n.what && <p className="mt-3 text-[15px] leading-relaxed">{n.what}</p>}
      <dl className="mt-3 space-y-1 text-sm">
        {n.actor && (
          <div>
            <dt className="inline text-muted">Company: </dt>
            <dd className="inline">
              {n.actor}
              {n.org_number && <span className="text-muted"> ({n.org_number})</span>}
            </dd>
          </div>
        )}
        {n.status && (
          <div>
            <dt className="inline text-muted">Status: </dt>
            <dd className="inline">{n.status}</dd>
          </div>
        )}
        <div>
          <dt className="inline text-muted">Power: </dt>
          <dd className="inline">
            {n.power_text || 'No electricity information in the source'}
            {figures.length > 0 && ` (${figures.join(', ')})`}
          </dd>
        </div>
        {n.event_date && (
          <div>
            <dt className="inline text-muted">Date: </dt>
            <dd className="inline">{n.event_date}</dd>
          </div>
        )}
      </dl>

      {(n.flags ?? []).length > 0 && (
        <ul className="mt-3 space-y-0.5 text-sm text-amber-300/90">
          {n.flags!.includes('social_source') && <li>Only source is a social media post.</li>}
          {n.flags!.includes('headline_only') && <li>Judged from the headline only: check the article.</li>}
          {n.flags!.includes('registered_address') && <li>Placed at the company's registered address, which may not be the site.</li>}
          {n.flags!.includes('town_only') && <li>Placed at the town only: the site's address isn't known.</li>}
        </ul>
      )}

      {n.note && <p className="mt-3 text-sm leading-relaxed text-fg/80">{n.note}</p>}

      <div className="mt-4 text-sm">
        {registry && n.sources.length === 0 && (
          <div className="text-muted">Source: Bolagsverket and SCB open data (company register, annual reports)</div>
        )}
        <div className="text-muted" hidden={registry && n.sources.length === 0}>
          {n.sources.length} source{n.sources.length === 1 ? '' : 's'}
        </div>
        <ul className="mt-1 space-y-0.5">
          {[...new Set([n.source_url, ...n.sources].filter((u): u is string => !!u && u.startsWith('http')))].map((u) => (
            <li key={u} className="truncate">
              <a href={u} target="_blank" rel="noreferrer" className="text-accent hover:underline">
                {host(u)}
              </a>
            </li>
          ))}
        </ul>
      </div>
      <p className="mt-4 text-xs text-muted">
        A closure doesn't mean the connection is free: the grid company may reallocate it or the owner may keep it.
      </p>
    </article>
  )
}
