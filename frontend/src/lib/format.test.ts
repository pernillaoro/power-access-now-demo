import { describe, expect, it } from 'vitest'
import { formatEnergy, formatMonth } from './format'

describe('format', () => {
  it('picks a readable energy unit', () => {
    expect(formatEnergy(135_913_870)).toBe('135.9 GWh')
    expect(formatEnergy(12_400)).toBe('12.4 MWh')
    expect(formatEnergy(950)).toBe('950 kWh')
    expect(formatEnergy(null)).toBe('–')
  })

  it('formats months', () => {
    expect(formatMonth('2026-12-01')).toBe('Dec 2026')
  })
})
