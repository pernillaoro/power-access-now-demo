import { describe, expect, it } from 'vitest'
import { NO_DATA, scoreColor } from './colors'

describe('scoreColor', () => {
  it('uses the ends of viridis for 0 and 100', () => {
    expect(scoreColor(0)).toEqual([68, 1, 84])
    expect(scoreColor(100)).toEqual([253, 231, 37])
  })

  it('interpolates between stops', () => {
    expect(scoreColor(50)).toEqual([33, 145, 140])
    const [r] = scoreColor(87.5)
    expect(r).toBeGreaterThan(94)
    expect(r).toBeLessThan(253)
  })

  it('clamps out-of-range scores and greys out missing ones', () => {
    expect(scoreColor(-10)).toEqual(scoreColor(0))
    expect(scoreColor(150)).toEqual(scoreColor(100))
    expect(scoreColor(null)).toEqual(NO_DATA)
  })
})
