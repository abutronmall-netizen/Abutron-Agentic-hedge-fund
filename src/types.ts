export type Page = 'overview' | 'research' | 'portfolio' | 'experiments' | 'strategies' | 'backtests' | 'risk' | 'activity'

export type StrategyStatus = 'demo' | 'validating' | 'rejected' | 'draft'

export interface Strategy {
  id: string
  name: string
  code: string
  family: string
  description: string
  hypothesis: string
  version: string
  status: StrategyStatus
  sharpe: number
  annualReturn: number
  maxDrawdown: number
  winRate: number
  profitFactor: number
  trades: number
  stability: number
  testPeriod: string
  change: number
  color: string
  tags: string[]
  lastRun: string
}

export type ExperimentResult = 'promoted' | 'rejected' | 'review' | 'running'

export interface Experiment {
  id: string
  name: string
  family: string
  created: string
  duration: string
  sharpe: number | null
  returnPct: number | null
  drawdown: number | null
  result: ExperimentResult
  reason: string
}

export interface ActivityItem {
  id: number
  type: 'success' | 'reject' | 'info' | 'risk'
  title: string
  detail: string
  time: string
}

export interface RiskSettings {
  maxDrawdown: number
  maxPosition: number
  maxDailyLoss: number
  minSharpe: number
  requireOos: boolean
  costStress: boolean
  demoOnly: boolean
}

export interface BacktestConfig {
  name: string
  family: 'Momentum' | 'Mean reversion' | 'Breakout'
  lookback: number
  threshold: number
  feeBps: number
  seed: number
}

export interface MetricSet {
  sharpe: number
  annualReturn: number
  maxDrawdown: number
  trades: number
  winRate: number
}

export interface EquityPoint {
  index: number
  date: string
  strategy: number
  benchmark: number
  phase: 'Train' | 'Validation' | 'Test'
}

export interface BacktestResult {
  id?: string
  createdAt?: string
  config: BacktestConfig
  train: MetricSet
  validation: MetricSet
  test: MetricSet
  equity: EquityPoint[]
  passed: boolean
  checks: { label: string; passed: boolean; value: string }[]
}
