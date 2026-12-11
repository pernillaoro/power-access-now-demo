import { useEffect, useMemo, useRef, useState } from 'react'
import type { MapViewState } from '@deck.gl/core'
import { API_URL, api, type AnySiteDetail, type NewsSignal, type OtherPoint, type Site, type SiteStats } from './lib/api'
import {
  DEFAULT_FILTERS, POWER_STEPS_KW, SIZE_STEPS_M2, applyView, baseFilter, fullRange, histogram, normalisedKw,
  priorityCounts, viewCounts, type Filters,
} from './lib/sites'
import { FilterPanel } from './components/FilterPanel'
import { SitesMap } from './components/SitesMap'
import { PRESETS, flyTo, type Preset } from './lib/mapView'
import { SiteList } from './components/SiteList'
import { OtherSiteCard, SiteCard } from './components/SiteCard'
import { NewsCard } from './components/NewsCard'

export default function App() {
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS)
  const [sites, setSites] = useState<Site[] | null>(null)
  const [stats, setStats] = useState<SiteStats | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [mapView, setMapView] = useState<MapViewState>(PRESETS.sweden)
  const [preset, setPreset] = useState<Preset | null>('sweden')
  const [error, setError] = useState<string | null>(null)
  const [retry, setRetry] = useState(0)
  const [openedOnce, setOpenedOnce] = useState(false)
  const asideRef = useRef<HTMLElement>(null)
  const [others, setOthers] = useState<OtherPoint[] | null>(null)
  const [otherDetail, setOtherDetail] = useState<AnySiteDetail | null>(null)
  const [news, setNews] = useState<NewsSignal[] | null>(null)
  const [newsId, setNewsId] = useState<number | null>(null)

  useEffect(() => {
    const ctrl = new AbortController()
    api.newsSignals(ctrl.signal).then(setNews).catch(() => {})
    return () => ctrl.abort()
  }, [retry])
  const selectedNews = news?.find((n) => n.id === newsId) ?? null

  // Listings without power info: loaded the first time they're switched on.
  useEffect(() => {
    if (!filters.showOthers || others) return
    const ctrl = new AbortController()
    api.otherPoints(ctrl.signal).then(setOthers).catch(() => {})
    return () => ctrl.abort()
  }, [filters.showOthers, others])

  // The card opens at the top of the side panel: bring it into view.
  useEffect(() => {
    if (selectedId != null || newsId != null) asideRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
  }, [selectedId, newsId])

  useEffect(() => {
    const ctrl = new AbortController()
    api
      .sites(filters.includeSamples, ctrl.signal)
      .then((s) => {
        setSites(s)
        setError(null)
      })
      .catch((e: Error) => e.name !== 'AbortError' && setError(e.message))
    return () => ctrl.abort()
  }, [filters.includeSamples, retry])

  useEffect(() => {
    const ctrl = new AbortController()
    api.stats(ctrl.signal).then(setStats).catch(() => {})
    return () => ctrl.abort()
  }, [retry])

  const base = useMemo(() => baseFilter(sites ?? [], filters), [sites, filters])
  const counts = useMemo(() => viewCounts(base), [base])
  // Priority counts ignore the priority filter itself (and follow the current view).
  const prioCounts = useMemo(() => {
    const all = baseFilter(sites ?? [], { ...filters, priorities: [] })
    return priorityCounts(applyView(all, filters.view).map((r) => r.site))
  }, [sites, filters])

  // Bars over each slider: sites in the current view, ignoring that slider's own range.
  const { powerCounts, sizeCounts } = useMemo(() => {
    const inView = (f: Filters) => applyView(baseFilter(sites ?? [], f), f.view).map((r) => r.site)
    const kws = inView({ ...filters, power: fullRange(POWER_STEPS_KW) }).flatMap((s) => normalisedKw(s)?.kw ?? [])
    const m2 = inView({ ...filters, size: fullRange(SIZE_STEPS_M2) }).flatMap((s) => s.size_max_m2 ?? s.size_min_m2 ?? [])
    return { powerCounts: histogram(kws, POWER_STEPS_KW), sizeCounts: histogram(m2, SIZE_STEPS_M2) }
  }, [sites, filters])
  const items = useMemo(() => applyView(base, filters.view), [base, filters.view])

  // First load: if nothing can be ranked yet, open on the sites that need verification.
  if (sites && !openedOnce) {
    setOpenedOnce(true)
    if (counts.ranking === 0 && counts.verify > 0) setFilters((f) => ({ ...f, view: 'verify' }))
  }

  const selected = sites?.find((s) => s.id === selectedId) ?? null
  // A grey dot (no power info) isn't in `sites`: load its detail for the card.
  const otherSelected = selectedId != null && sites != null && !selected
  useEffect(() => {
    if (!otherSelected || selectedId == null) return
    const ctrl = new AbortController()
    api.site(selectedId, ctrl.signal).then(setOtherDetail).catch(() => {})
    return () => ctrl.abort()
  }, [otherSelected, selectedId])
  const selectedRank = items.find((r) => r.site.id === selectedId)?.rank ?? null

  const selectAndFly = (id: number) => {
    const s = sites?.find((x) => x.id === id)
    setSelectedId(id)
    setNewsId(null)
    if (s) {
      setMapView(flyTo({ longitude: s.lon, latitude: s.lat, zoom: 11.5 }))
      setPreset(null)
    }
  }
  const choosePreset = (p: Preset) => {
    setMapView(flyTo(PRESETS[p]))
    setPreset(p)
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex min-h-0 flex-1">
        <FilterPanel filters={filters} onFilters={setFilters} counts={counts}
          priorityCounts={prioCounts}
          powerCounts={powerCounts}
          sizeCounts={sizeCounts}
          otherCount={others?.length ?? null}
          newsCount={news?.length ?? null}
        />

        <main className="relative min-w-0 flex-1 bg-ink-950">
          <SitesMap
            items={items}
            selectedId={selectedId}
            onSelect={setSelectedId}
            view={mapView}
            preset={preset}
            onPreset={choosePreset}
            colorBy={filters.colorBy}
            others={filters.showOthers ? (others ?? []) : []}
            news={filters.showNews ? (news ?? []) : []}
            selectedNewsId={newsId}
            onSelectNews={setNewsId}
          />
          {!sites && !error && (
            <div className="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden">
              <div className="loading-bar h-full w-1/3 bg-accent shadow-[0_0_12px_var(--color-accent)]" />
            </div>
          )}
          {error && (
            <ErrorBanner
              message={error}
              onRetry={() => {
                setError(null)
                setRetry((r) => r + 1)
              }}
            />
          )}
        </main>

        <aside ref={asideRef} className="flex w-[400px] shrink-0 flex-col gap-6 overflow-y-auto border-l border-ink-700 bg-ink-900 px-6 py-7">
          {selectedNews && <NewsCard signal={selectedNews} onClose={() => setNewsId(null)} />}
          {selected && <SiteCard site={selected} rank={selectedRank} onClose={() => setSelectedId(null)} />}
          {otherSelected && otherDetail?.id === selectedId && (
            <OtherSiteCard site={otherDetail} onClose={() => setSelectedId(null)} />
          )}
          <SiteList
            items={items}
            view={filters.view}
            selectedId={selectedId}
            onSelect={selectAndFly}
            verifyCount={counts.verify}
            colorBy={filters.colorBy}
            onShowVerify={() => setFilters({ ...filters, view: 'verify' })}
          />
        </aside>
      </div>

      <footer className="flex items-center justify-between gap-6 border-t border-ink-700 bg-ink-900 px-7 py-2.5 text-[13px] text-muted">
        <span>
          {sites ? (
            <>
              <span className="font-medium text-fg">{base.length}</span> sites ·{' '}
              <span className="font-medium text-fg">{counts.ranking}</span> with kW free today ·{' '}
              <span className="font-medium text-fg">{counts.verify}</span> to verify
              {stats?.last_seen && <> · as of {new Date(stats.last_seen).toLocaleDateString('en-GB')}</>}
              {stats && stats.stored_sites > 0 && (
                <>
                  {' '}· <span className="font-medium text-fg">{stats.stored_sites.toLocaleString('en-GB')}</span> stored ·
                  to do {stats.todo.verify.toLocaleString('en-GB')} verify, {stats.todo.complete.toLocaleString('en-GB')}{' '}
                  complete, {stats.todo.extrapolate.toLocaleString('en-GB')} estimate (
                  <a className="text-accent hover:underline" href={`${API_URL}/api/worklist?format=csv&limit=10000`}>
                    CSV
                  </a>
                  )
                </>
              )}
            </>
          ) : (
            '…'
          )}{' '}
          · <span className="text-amber-300/90">
            kW free today: stated, or a vacant unit's connection; not confirmed
          </span>
        </span>
        <span className="shrink-0">Listings: Objektvision, Lokalguiden, landlords, brokers · © OpenStreetMap · © CARTO</span>
      </footer>
    </div>
  )
}

function ErrorBanner({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="absolute left-1/2 top-6 z-10 w-[min(560px,90%)] -translate-x-1/2 rounded-xl border border-danger/50 bg-ink-800/95 px-5 py-4 shadow-2xl backdrop-blur">
      <div className="flex items-start gap-4">
        <span className="mt-0.5 text-xl text-danger">⚠</span>
        <div className="flex-1">
          <p className="font-semibold">Can't load sites from the EnergyAds API</p>
          <p className="mt-1 text-sm text-muted">
            {message} Check that the API is running{API_URL ? '' : ' (make run)'} and has data (make seed).
          </p>
        </div>
        <button
          type="button"
          onClick={onRetry}
          className="rounded-lg border border-accent/60 px-3 py-1.5 text-sm font-medium text-accent hover:bg-accent/10"
        >
          Retry
        </button>
      </div>
    </div>
  )
}
