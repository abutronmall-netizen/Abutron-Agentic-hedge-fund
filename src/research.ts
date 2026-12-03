import type { BacktestConfig, BacktestResult, EquityPoint, MetricSet } from './types'

function randomGenerator(seed: number) {
  let value = seed >>> 0
  return () => {
    value = (value * 1664525 + 1013904223) >>> 0
    return value / 4294967296
  }
}

function normal(random: () => number) {
  const u = Math.max(random(), 1e-9)
  const v = Math.max(random(), 1e-9)
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v)
}

function metrics(returns: number[], positions: number[]): MetricSet {
  if (!returns.length) return { sharpe: 0, annualReturn: 0, maxDrawdown: 0, trades: 0, winRate: 0 }
  const mean = returns.reduce((a, b) => a + b, 0) / returns.length
  const variance = returns.reduce((sum, value) => sum + (value - mean) ** 2, 0) / Math.max(1, returns.length - 1)
  const std = Math.sqrt(variance)
  let equity = 1
  let peak = 1
  let maxDrawdown = 0
  returns.forEach((value) => {
    equity *= 1 + value
    peak = Math.max(peak, equity)
    maxDrawdown = Math.min(maxDrawdown, (equity / peak - 1) * 100)
  })
  const active = returns.filter((_, index) => positions[index] !== 0)
  return {
    sharpe: std ? (mean / std) * Math.sqrt(252) : 0,
    annualReturn: (equity ** (252 / returns.length) - 1) * 100,
    maxDrawdown,
    trades: positions.reduce((sum, value, index) => sum + (index > 0 && value !== positions[index - 1] ? 1 : 0), 0),
    winRate: active.length ? (active.filter((value) => value > 0).length / active.length) * 100 : 0,
  }
}

const roundMetrics = (value: MetricSet): MetricSet => ({
  sharpe: Number(value.sharpe.toFixed(2)),
  annualReturn: Number(value.annualReturn.toFixed(1)),
  maxDrawdown: Number(value.maxDrawdown.toFixed(1)),
  trades: value.trades,
  winRate: Number(value.winRate.toFixed(1)),
})

/**
 * Deterministic research engine for the demo workbench. Prices are synthetic,
 * signals are lagged one session, and the holdout segment is never optimized.
 */
export function runBacktest(config: BacktestConfig): BacktestResult {
  const random = randomGenerator(config.seed)
  const length = 504
  const closes: number[] = [100]
  const sessionDates: string[] = []
  const sessionCursor = new Date(Date.UTC(2024, 11, 2))
  while (sessionDates.length < length) {
    const day = sessionCursor.getUTCDay()
    if (day !== 0 && day !== 6) sessionDates.push(sessionCursor.toISOString().slice(0, 10))
    sessionCursor.setUTCDate(sessionCursor.getUTCDate() + 1)
  }
  const marketReturns: number[] = []
  for (let i = 1; i < length; i += 1) {
    const regime = Math.sin(i / 47) * 0.00045 + Math.sin(i / 113) * 0.0003
    const shock = normal(random) * (0.0065 + 0.0025 * (0.5 + 0.5 * Math.sin(i / 71)))
    const dailyReturn = 0.00025 + regime + shock
    marketReturns.push(dailyReturn)
    closes.push(closes[i - 1] * (1 + dailyReturn))
  }

  const rawPositions = closes.map((_, i) => {
    if (i < config.lookback + 1) return 0
    const window = closes.slice(i - config.lookback, i)
    const mean = window.reduce((a, b) => a + b, 0) / window.length
    const momentum = closes[i - 1] / window[0] - 1
    const std = Math.sqrt(window.reduce((sum, value) => sum + (value - mean) ** 2, 0) / window.length)
    const zScore = std ? (closes[i - 1] - mean) / std : 0
    if (config.family === 'Momentum') return momentum > config.threshold / 100 ? 1 : 0
    if (config.family === 'Mean reversion') return zScore < -config.threshold / 10 ? 1 : 0
    const previousRange = Math.max(...window) - Math.min(...window)
    return closes[i - 1] > mean + previousRange * (config.threshold / 100) ? 1 : 0
  })

  // Trade on the next close: signal[i - 1] earns return[i].
  const positions = rawPositions.map((_, i) => (i === 0 ? 0 : rawPositions[i - 1]))
  const netReturns = marketReturns.map((marketReturn, index) => {
    const i = index + 1
    const turnover = Math.abs(positions[i] - positions[i - 1])
    return positions[i] * marketReturn - turnover * (config.feeBps / 10000)
  })

  const trainEnd = 302
  const validationEnd = 403
  const slice = (from: number, to: number) => metrics(netReturns.slice(from, to), positions.slice(from + 1, to + 1))
  const train = roundMetrics(slice(0, trainEnd))
  const validation = roundMetrics(slice(trainEnd, validationEnd))
  const test = roundMetrics(slice(validationEnd, netReturns.length))

  let strategyEquity = 100
  let benchmarkEquity = 100
  const equity: EquityPoint[] = [{ index: 0, date: sessionDates[0], strategy: 100, benchmark: 100, phase: 'Train' }]
  netReturns.forEach((value, index) => {
    strategyEquity *= 1 + value
    benchmarkEquity *= 1 + marketReturns[index]
    if (index % 4 === 0 || index === netReturns.length - 1) {
      equity.push({
        index: index + 1,
        date: sessionDates[index + 1],
        strategy: Number(strategyEquity.toFixed(2)),
        benchmark: Number(benchmarkEquity.toFixed(2)),
        phase: index < trainEnd ? 'Train' : index < validationEnd ? 'Validation' : 'Test',
      })
    }
  })

  const degradation = train.sharpe > 0 ? (train.sharpe - test.sharpe) / train.sharpe : 1
  const checks = [
    { label: 'Out-of-sample Sharpe ≥ 0.80', passed: test.sharpe >= 0.8, value: test.sharpe.toFixed(2) },
    { label: 'Max drawdown within 12%', passed: Math.abs(test.maxDrawdown) <= 12, value: `${test.maxDrawdown.toFixed(1)}%` },
    { label: 'Validation degradation below 45%', passed: degradation < 0.45, value: `${Math.max(0, degradation * 100).toFixed(0)}%` },
    { label: 'Positive return after costs', passed: test.annualReturn > 0, value: `${test.annualReturn.toFixed(1)}%` },
  ]
  return { config, train, validation, test, equity, checks, passed: checks.every((check) => check.passed) }
}
