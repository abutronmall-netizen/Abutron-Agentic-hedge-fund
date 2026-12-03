import { describe, expect, it } from 'vitest'
import { calculateScenarioImpact, navImpactThousands } from './portfolioMath'

const positions = [
  { weight: 4.8, beta: 1.65, tags: ['equity', 'ai'] },
  { weight: 18, beta: 1, tags: ['equity'] },
  { weight: -6, beta: 1, tags: ['rates'] },
  { weight: 54.7, beta: 0, tags: [] },
]

describe('portfolio scenario math', () => {
  it('uses only positions tagged for the scenario', () => {
    expect(calculateScenarioImpact(positions, 'ai', -0.15)).toBeCloseTo(-1.188)
  })

  it('scales linearly with the selected shock multiplier', () => {
    const base = calculateScenarioImpact(positions, 'equity', -0.1)
    expect(calculateScenarioImpact(positions, 'equity', -0.1, 2)).toBeCloseTo(base * 2)
  })

  it('lets a short duration position offset a bond-price shock', () => {
    expect(calculateScenarioImpact(positions, 'rates', -0.08)).toBeCloseTo(0.48)
  })

  it('converts percentage impact to NAV thousands correctly', () => {
    expect(navImpactThousands(10_420_000, -5)).toBeCloseTo(-521)
  })
})
