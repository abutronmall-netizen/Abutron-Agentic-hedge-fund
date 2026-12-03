export interface ScenarioPosition {
  weight: number
  beta: number
  tags: string[]
}

/**
 * First-order scenario impact as a percentage of NAV. Position weights are
 * expressed as percentages, so a 4.8% position has weight = 4.8.
 */
export function calculateScenarioImpact(
  positions: ScenarioPosition[],
  tag: string,
  shock: number,
  multiplier = 1,
): number {
  if (!Number.isFinite(shock) || !Number.isFinite(multiplier) || multiplier < 0) {
    throw new Error('Scenario shock and multiplier must be finite; multiplier cannot be negative.')
  }
  return positions
    .filter((position) => position.tags.includes(tag))
    .reduce((sum, position) => sum + position.weight * position.beta * shock, 0) * multiplier
}

export function navImpactThousands(navDollars: number, impactPercent: number): number {
  return (navDollars * (impactPercent / 100)) / 1000
}
