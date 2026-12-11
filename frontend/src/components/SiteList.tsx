import { AnimatePresence, motion } from 'motion/react'
import type { Site } from '../lib/api'
import { css } from '../lib/colors'
import { PRIORITY, powerFigures, priority, siteColor, sitePlace, siteTitle, type ColorBy, type RankedSite, type View } from '../lib/sites'
import { Section } from './Panel'

interface Props {
  items: RankedSite[]
  view: View
  selectedId: number | null
  onSelect: (id: number) => void
  onShowVerify: () => void
  verifyCount: number
  colorBy: ColorBy
}

const TITLES: Record<View, string> = {
  ranking: 'Ranking · kW free today',
  verify: 'Needs verification',
  all: 'All sites with power',
}

export function SiteList({ items, view, selectedId, onSelect, onShowVerify, verifyCount, colorBy }: Props) {
  return (
    <Section title={TITLES[view]} aside={<span className="text-sm tabular-nums text-muted">{items.length}</span>}>
      {items.length === 0 ? (
        <Empty view={view} verifyCount={verifyCount} onShowVerify={onShowVerify} />
      ) : (
        <ol className="space-y-1.5">
          <AnimatePresence initial={false}>
            {items.map(({ site: s, rank }) => {
              const selected = s.id === selectedId
              return (
                <motion.li
                  key={s.id}
                  layout
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  transition={{ type: 'spring', stiffness: 420, damping: 36 }}
                >
                  <button
                    type="button"
                    onClick={() => onSelect(s.id)}
                    className={`grid w-full grid-cols-[1.75rem_1fr] gap-x-3 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                      selected ? 'border-accent bg-accent/10' : 'border-transparent hover:bg-ink-700'
                    }`}
                  >
                    <span className="flex h-6 items-center">
                      {rank != null ? (
                        <span className="text-lg font-semibold tabular-nums text-muted">{rank}</span>
                      ) : (
                        <span className="h-3 w-3 rounded-full" style={{ background: css(siteColor(s, colorBy)) }} />
                      )}
                    </span>
                    <span className="min-w-0">
                      <span className="flex items-baseline gap-2">
                        <span className="truncate text-[15px] font-medium">{siteTitle(s)}</span>
                        {s.power.expansion_mentioned && (
                          <span className="shrink-0 text-xs font-medium text-accent" title="Expansion mentioned">
                            ↑ exp
                          </span>
                        )}
                        {s.is_sample && <span className="shrink-0 text-xs text-amber-300/90">example</span>}
                      </span>
                      <span className="flex justify-between gap-3 text-sm text-muted">
                        <span className="truncate">{sitePlace(s)}</span>
                        <span className="shrink-0 text-xs font-medium" style={{ color: css(PRIORITY[priority(s)].color) }}>
                          {PRIORITY[priority(s)].label}
                        </span>
                      </span>
                      <PowerLine site={s} color={css(siteColor(s, colorBy))} />
                    </span>
                  </button>
                </motion.li>
              )
            })}
          </AnimatePresence>
        </ol>
      )}
    </Section>
  )
}

function Empty({ view, verifyCount, onShowVerify }: { view: View; verifyCount: number; onShowVerify: () => void }) {
  return (
    <div className="rounded-lg border border-dashed border-ink-600 px-4 py-5 text-sm leading-relaxed text-muted">
      {view === 'ranking' ? (
        <>
          <p>No listing here says how many kW are free today, so nothing can be ranked yet.</p>
          {verifyCount > 0 && (
            <button type="button" onClick={onShowVerify} className="mt-3 font-medium text-accent hover:underline">
              See {verifyCount} sites that need verification →
            </button>
          )}
        </>
      ) : (
        <p>No sites match these filters.</p>
      )}
    </div>
  )
}

/** Power and current only; size and the rest are in the card. */
function PowerLine({ site, color }: { site: Site; color: string }) {
  const f = powerFigures(site)
  if (!f) return <span className="mt-1.5 block text-sm text-muted">No size given</span>
  return (
    <span className="mt-1.5 grid grid-cols-2 gap-3 tabular-nums">
      <span className="text-[15px] font-semibold" style={{ color }}>
        {f.kwLabel}
      </span>
      <span className="text-[15px] text-fg/80">{f.ampLabel}</span>
    </span>
  )
}
