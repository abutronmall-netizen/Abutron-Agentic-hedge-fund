import { describe, expect, it } from 'vitest'
import { runBacktest } from './research'

const config = { name: 'Test', family: 'Momentum' as const, lookback: 20, threshold: 1, feeBps: 5, seed: 42 }

describe('research engine', () => {
  it('is deterministic', () => {
    expect(runBacktest(config)).toEqual(runBacktest(config))
  })

  it('keeps train, validation and test windows separate', () => {
    const result = runBacktest(config)
    expect(result.equity[0].phase).toBe('Train')
    expect(result.equity.some((point) => point.phase === 'Validation')).toBe(true)
    expect(result.equity.at(-1)?.phase).toBe('Test')
  })

  it('charges transaction costs', () => {
    const free = runBacktest({ ...config, feeBps: 0 })
    const costly = runBacktest({ ...config, feeBps: 50 })
    expect(costly.test.annualReturn).toBeLessThan(free.test.annualReturn)
  })

  it('uses ordered business-day sessions for the equity series', () => {
    const result = runBacktest(config)
    const timestamps = result.equity.map((point) => new Date(`${point.date}T00:00:00Z`).getTime())
    expect([...timestamps].sort((a, b) => a - b)).toEqual(timestamps)
    result.equity.forEach((point) => {
      const day = new Date(`${point.date}T00:00:00Z`).getUTCDay()
      expect(day).toBeGreaterThan(0)
      expect(day).toBeLessThan(6)
    })
  })

  it('produces finite metrics and explicit risk checks', () => {
    const result = runBacktest(config)
    expect(Number.isFinite(result.test.sharpe)).toBe(true)
    expect(Number.isFinite(result.test.maxDrawdown)).toBe(true)
    expect(result.checks).toHaveLength(4)
    expect(result.passed).toBe(result.checks.every((check) => check.passed))
  })
})
