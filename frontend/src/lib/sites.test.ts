import { describe, expect, it } from 'vitest'
import type { Site, SitePower } from './api'
import {
  DEFAULT_FILTERS, PRIORITY_1_MIN_KW, PRIORITY_2_MIN_KW, ampsToKw, applyView, baseFilter, formatSize, kwToAmps,
  POWER_STEPS_KW, SIZE_STEPS_M2, STATUS_TEXT, histogram, inRange, normalisedKw, powerMatches, sizeMatches, powerFigures, priority, priorityCounts, sortSites, viewCounts,
} from './sites'

const power = (p: Partial<SitePower>): SitePower => ({
  category: 'needs_verification', available_kw: null, available_basis: null, blocks_today: null, connection_kw: null, fuse_amps: null,
  expansion_mentioned: false, expansion_mode: null, expansion_potential_kw: null, expansion_blocks: null,
  expansion_timing: null, expansion_conditions: null, evidence_sentence: null, verified_kw: null, ...p,
})
const site = (id: number, p: Partial<SitePower>, extra: Partial<Site> = {}): Site => ({
  id, address: `Gatan ${id}`, city: 'Ort', lat: 59, lon: 18, geo_precision: null, sources: [], property_types: [], is_industrial: true,
  deal_type: 'rent', size_min_m2: null, size_max_m2: null, area_name: null, landlord: null, published_on: null,
  summary: null, note: null, url: null, is_sample: false, power: power(p),
  power_flags: [], todo: [], missing: [], todo_note: null, grid_zone: null, carbon: null, ...extra,
})

describe('sites', () => {

  it('sorts available sites first, then by stated power', () => {
    const sorted = sortSites([
      site(1, { fuse_amps: 250 }),
      site(2, { fuse_amps: 800 }),
      site(3, { category: 'available_now', available_kw: 200, blocks_today: 2 }),
    ])
    expect(sorted.map((s) => s.id)).toEqual([3, 2, 1])
  })

  it('formats size ranges', () => {
    expect(formatSize(site(1, {}, { size_min_m2: 2304, size_max_m2: 14377 }))).toBe('2,304–14,377 m²')
    expect(formatSize(site(1, {}, { size_min_m2: 79, size_max_m2: 79 }))).toBe('79 m²')
  })
})

describe('views', () => {
  const sites = [
    site(1, { category: 'available_now', available_kw: 710, blocks_today: 7 }),
    site(2, { category: 'available_now', available_kw: 790, blocks_today: 7, expansion_mentioned: true }),
    site(3, { category: 'below_threshold', available_kw: 60, blocks_today: 0 }),
    site(4, { fuse_amps: 500 }, { address: 'Örkroken 17', area_name: 'Ältaberg, Nacka' }),
  ]

  it('ranks by exact kW: 790 above 710', () => {
    expect(applyView(sites, 'ranking').map((r) => [r.site.id, r.rank])).toEqual([[2, 1], [1, 2]])
  })

  it('splits needs verification and counts each view', () => {
    expect(applyView(sites, 'verify').map((r) => r.site.id)).toEqual([4])
    expect(viewCounts(sites)).toEqual({ ranking: 2, verify: 1, all: 4 })
  })

  it('filters on expansion and on place, ignoring accents', () => {
    expect(baseFilter(sites, { ...DEFAULT_FILTERS, expansionOnly: true }).map((s) => s.id)).toEqual([2])
    expect(baseFilter(sites, { ...DEFAULT_FILTERS, query: 'alta' }).map((s) => s.id)).toEqual([4])
  })
})

describe('connection size priority (docs/Connection size prioritisation rule)', () => {
  // The document's table: amperes at 400 V -> kW at cos φ 0.95.
  it.each([
    [25, 16], [63, 41], [100, 66], [160, 105], [250, 165], [400, 263], [630, 415], [1000, 658], [1600, 1053],
  ])('%i A ≈ %i kW', (a, kw) => {
    expect(Math.round(ampsToKw(a))).toBe(kw)
  })

  it('needs about 152 A for 100 kW and 1,520 A for 1 MW', () => {
    expect(Math.round(kwToAmps(100))).toBe(152)
    expect(Math.round(kwToAmps(1000) / 10) * 10).toBe(1520)
  })

  it.each([
    [{ connection_kw: 150000 }, 'p1'],
    [{ connection_kw: 500 }, 'p1'],
    [{ fuse_amps: 800 }, 'p1'], // 526 kW
    [{ fuse_amps: 630 }, 'p2'], // 415 kW
    [{ fuse_amps: 750 }, 'p2'], // 494 kW
    [{ fuse_amps: 80 }, 'p2'], // 53 kW
    [{ fuse_amps: 63 }, 'p3'], // 41 kW
    [{ category: 'available_now', available_kw: 450, blocks_today: 4, fuse_amps: 1600 }, 'p2'],
    [{}, 'none'],
  ] as [Partial<SitePower>, string][])('%o -> %s', (p, prio) => {
    expect(priority(site(1, p))).toBe(prio)
  })

  it('gives the same priority whether the size is in A, kW or MW', () => {
    const kw = Math.round(ampsToKw(1000))
    expect(priority(site(1, { fuse_amps: 1000 }))).toBe(priority(site(2, { connection_kw: kw })))
    expect(priority(site(3, { connection_kw: 2000 }))).toBe('p1')
  })

  it('no standard fuse size sits within 5 % of a threshold', () => {
    const fuses = [63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600]
    for (const t of [PRIORITY_2_MIN_KW, PRIORITY_1_MIN_KW]) {
      for (const a of fuses) expect(Math.abs(ampsToKw(a) - t) / t).toBeGreaterThan(0.05)
    }
  })

  it('filters and counts by priority', () => {
    const sites = [site(1, { fuse_amps: 800 }), site(2, { fuse_amps: 200 }), site(3, {})]
    expect(priorityCounts(sites)).toEqual({ p1: 1, p2: 1, p3: 0, none: 1 })
    expect(baseFilter(sites, { ...DEFAULT_FILTERS, priorities: ['p1', 'none'] }).map((s) => s.id)).toEqual([1, 3])
  })
})

describe('vacant units counted as available', () => {
  it('keeps showing the fuse conversion behind the kW free today', () => {
    const s = site(1, { category: 'available_now', available_kw: 527, blocks_today: 5, available_basis: 'fuse_at_400v', fuse_amps: 800 })
    expect(normalisedKw(s)).toEqual({ kw: 527, from: 'fuse', amps: 800 })
    expect(powerFigures(s)?.status).toBe('free_team')
    expect(powerFigures(site(2, { category: 'available_now', available_kw: 450, blocks_today: 4, available_basis: 'listing' }))?.status).toBe('free_stated')
    expect(powerFigures(site(3, { connection_kw: 450 }))?.status).toBe('connection')
    expect(STATUS_TEXT.free_team).toMatch(/team's judgement/)
  })
})

describe('power and size sliders', () => {
  it('treats the top step as open-ended', () => {
    const top = POWER_STEPS_KW.length - 1
    expect(inRange(150000, [3, top], POWER_STEPS_KW)).toBe(true) // ≥ 500 kW, no upper limit
    expect(inRange(150000, [3, 5], POWER_STEPS_KW)).toBe(false) // 500 kW – 2.5 MW
    expect(inRange(500, [3, 5], POWER_STEPS_KW)).toBe(true)
  })

  it('filters power on the normalised kW, so 800 A counts as 527 kW', () => {
    expect(powerMatches(site(1, { fuse_amps: 800 }), [3, 4])).toBe(true) // 500 kW – 1 MW
    expect(powerMatches(site(1, { fuse_amps: 600 }), [3, 4])).toBe(false) // ≈ 395 kW
    expect(powerMatches(site(1, {}), [3, 4])).toBe(false) // no figure: out once the slider moves
    expect(powerMatches(site(1, {}), [0, POWER_STEPS_KW.length - 1])).toBe(true)
  })

  it('matches size ranges that overlap the selection', () => {
    const s = site(1, {}, { size_min_m2: 2000, size_max_m2: 5600 })
    expect(sizeMatches(s, [4, 5])).toBe(true) // 5,000–10,000 overlaps
    expect(sizeMatches(s, [0, 1])).toBe(false) // 0–500
    expect(sizeMatches(site(2, {}), [0, 1])).toBe(false) // unknown size
    expect(sizeMatches(site(3, {}, { size_min_m2: 79, size_max_m2: 79 }), [0, 1])).toBe(true)
    expect(SIZE_STEPS_M2[0]).toBe(0)
  })

  it('counts values per step interval', () => {
    expect(histogram([50, 99, 100, 527, 150000], POWER_STEPS_KW)).toEqual([2, 1, 0, 1, 0, 0, 0, 1])
  })
})

describe('uniform power figures: kW and A at 400 V everywhere', () => {
  it.each([
    // the stated figure as written; the other converted and marked ≈
    [{ fuse_amps: 600 }, '≈ 395 kW', '600 A', 'amps'],
    [{ category: 'available_now', available_kw: 527, blocks_today: 5, available_basis: 'fuse_at_400v', fuse_amps: 800 }, '≈ 527 kW', '800 A', 'amps'],
    [{ connection_kw: 550 }, '550 kW', '≈ 836 A', 'kw'],
    [{ category: 'available_now', available_kw: 450, blocks_today: 4, available_basis: 'listing' }, '450 kW', '≈ 684 A', 'kw'],
    [{ connection_kw: 30000 }, '30,000 kW', '≈ 45,580 A', 'kw'],
  ] as [Partial<SitePower>, string, string, string][])('%o', (p, kw, amps, stated) => {
    const f = powerFigures(site(1, p))!
    expect([f.kwLabel, f.ampLabel, f.stated]).toEqual([kw, amps, stated])
  })
  it('has nothing to show without a figure', () => {
    expect(powerFigures(site(1, {}))).toBeNull()
  })
})
