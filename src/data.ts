import type { ActivityItem, Experiment, Strategy } from './types'

export const strategies: Strategy[] = [
  {
    id: 'atlas', name: 'Momentum Atlas', code: 'MOM–A17', family: 'Cross-sectional momentum',
    description: 'Medium-term momentum with volatility-scaled positioning across liquid US equities.',
    hypothesis: 'Persistent relative strength, normalized by realized volatility, survives costs and remains stable across unseen regimes.',
    version: 'v1.7.2', status: 'demo', sharpe: 1.84, annualReturn: 18.6, maxDrawdown: -7.2,
    winRate: 58.4, profitFactor: 1.62, trades: 184, stability: 87, testPeriod: 'Jan – Nov 2026',
    change: 12.4, color: '#315e4b', tags: ['US equities', 'Daily', 'Long / short'], lastRun: 'Today, 04:12',
  },
  {
    id: 'harbor', name: 'Harbor Reversion', code: 'REV–H04', family: 'Mean reversion',
    description: 'Short-horizon dislocation capture with strict liquidity and exposure constraints.',
    hypothesis: 'Temporary liquidity-driven dislocations revert within five sessions when volatility remains below the 80th percentile.',
    version: 'v0.9.4', status: 'demo', sharpe: 1.46, annualReturn: 12.8, maxDrawdown: -5.8,
    winRate: 61.2, profitFactor: 1.48, trades: 267, stability: 81, testPeriod: 'Jan – Nov 2026',
    change: 8.7, color: '#728a60', tags: ['US equities', 'Daily', 'Market neutral'], lastRun: 'Today, 04:08',
  },
  {
    id: 'drift', name: 'Drift Breakout', code: 'BRK–D11', family: 'Volatility breakout',
    description: 'Regime-aware breakout model with adaptive exits and gap-risk controls.',
    hypothesis: 'Range expansions following compressed volatility produce asymmetric returns in high-liquidity regimes.',
    version: 'v2.1.0', status: 'demo', sharpe: 1.21, annualReturn: 10.4, maxDrawdown: -8.9,
    winRate: 46.8, profitFactor: 1.71, trades: 96, stability: 76, testPeriod: 'Jan – Nov 2026',
    change: 6.2, color: '#9c8d65', tags: ['ETF', 'Daily', 'Long only'], lastRun: 'Today, 03:58',
  },
  {
    id: 'signal', name: 'Signal Weaver', code: 'MOM–S22', family: 'Cross-sectional momentum',
    description: 'Multi-horizon trend ensemble currently in walk-forward validation.',
    hypothesis: 'Combining independent trend horizons reduces parameter sensitivity without diluting expected return.',
    version: 'v0.4.1', status: 'validating', sharpe: 0.92, annualReturn: 8.1, maxDrawdown: -10.6,
    winRate: 52.1, profitFactor: 1.25, trades: 142, stability: 64, testPeriod: 'Validation pending',
    change: 3.4, color: '#75838d', tags: ['US equities', 'Daily'], lastRun: 'Today, 03:42',
  },
  {
    id: 'echo', name: 'Echo Carry', code: 'REV–E09', family: 'Mean reversion',
    description: 'Overnight reversal candidate rejected after realistic execution costs.',
    hypothesis: 'End-of-day extremes partially reverse during the next session.',
    version: 'v0.3.0', status: 'rejected', sharpe: 0.34, annualReturn: 2.2, maxDrawdown: -14.1,
    winRate: 49.3, profitFactor: 0.98, trades: 318, stability: 31, testPeriod: 'Jan – Nov 2026',
    change: -1.8, color: '#a56f65', tags: ['US equities', 'Intraday'], lastRun: 'Yesterday, 23:18',
  },
]

export const initialExperiments: Experiment[] = [
  { id: 'EXP–1184', name: 'Momentum Atlas · A17', family: 'Momentum', created: '04:12', duration: '3m 42s', sharpe: 1.84, returnPct: 18.6, drawdown: -7.2, result: 'promoted', reason: 'Passed all validation and risk gates' },
  { id: 'EXP–1183', name: 'Harbor Reversion · H04', family: 'Mean reversion', created: '04:08', duration: '4m 08s', sharpe: 1.46, returnPct: 12.8, drawdown: -5.8, result: 'promoted', reason: 'Stable across 4 of 4 test windows' },
  { id: 'EXP–1182', name: 'Drift Breakout · D11', family: 'Breakout', created: '03:58', duration: '2m 56s', sharpe: 1.21, returnPct: 10.4, drawdown: -8.9, result: 'promoted', reason: 'Promoted to paper portfolio' },
  { id: 'EXP–1181', name: 'Signal Weaver · S22', family: 'Momentum', created: '03:42', duration: '5m 14s', sharpe: 0.92, returnPct: 8.1, drawdown: -10.6, result: 'review', reason: 'Awaiting final walk-forward window' },
  { id: 'EXP–1180', name: 'Echo Carry · E09', family: 'Mean reversion', created: '03:31', duration: '3m 19s', sharpe: 0.34, returnPct: 2.2, drawdown: -14.1, result: 'rejected', reason: 'OOS Sharpe below 0.80 threshold' },
  { id: 'EXP–1179', name: 'Range Rover · R08', family: 'Breakout', created: '03:17', duration: '2m 47s', sharpe: 0.61, returnPct: 4.7, drawdown: -16.8, result: 'rejected', reason: 'Exceeded 12% max drawdown limit' },
  { id: 'EXP–1178', name: 'Northstar · N16', family: 'Momentum', created: '03:02', duration: '4m 33s', sharpe: 0.72, returnPct: 7.9, drawdown: -9.4, result: 'rejected', reason: 'Failed cost stress test at 2× fees' },
  { id: 'EXP–1177', name: 'Aster Mean · A05', family: 'Mean reversion', created: '02:48', duration: '3m 04s', sharpe: 0.18, returnPct: -1.4, drawdown: -11.2, result: 'rejected', reason: 'Negative out-of-sample expectancy' },
  { id: 'EXP–1176', name: 'Kinetic Trend · K14', family: 'Momentum', created: '02:33', duration: '4m 51s', sharpe: 0.77, returnPct: 6.3, drawdown: -8.6, result: 'rejected', reason: 'Validation degradation above 45%' },
]

export const initialActivity: ActivityItem[] = [
  { id: 1, type: 'success', title: 'Momentum Atlas promoted to demo', detail: 'OOS Sharpe 1.84 · All 6 guardrails passed', time: '04:12' },
  { id: 2, type: 'reject', title: 'Echo Carry rejected', detail: 'Performance did not survive unseen data', time: '03:31' },
  { id: 3, type: 'risk', title: 'Range Rover blocked by risk guard', detail: 'Max drawdown of 16.8% exceeded 12% limit', time: '03:17' },
  { id: 4, type: 'info', title: 'Research cycle #048 started', detail: '24 hypotheses queued · Data snapshot verified', time: '02:30' },
  { id: 5, type: 'success', title: 'Market data snapshot sealed', detail: '2,418 instruments · No look-ahead fields detected', time: '02:28' },
  { id: 6, type: 'info', title: 'Parameter search completed', detail: '144 variants evaluated on training data only', time: '02:14' },
]

export const chartData = [
  { date: 'Jan 02', strategy: 100, benchmark: 100, phase: 'Train' },
  { date: 'Jan 22', strategy: 101.4, benchmark: 100.8, phase: 'Train' },
  { date: 'Feb 12', strategy: 103.9, benchmark: 101.1, phase: 'Train' },
  { date: 'Mar 05', strategy: 103.1, benchmark: 99.8, phase: 'Train' },
  { date: 'Mar 26', strategy: 106.8, benchmark: 102.4, phase: 'Train' },
  { date: 'Apr 16', strategy: 108.2, benchmark: 104.1, phase: 'Train' },
  { date: 'May 08', strategy: 111.7, benchmark: 103.8, phase: 'Train' },
  { date: 'May 29', strategy: 110.9, benchmark: 105.2, phase: 'Train' },
  { date: 'Jun 19', strategy: 114.8, benchmark: 107.5, phase: 'Validation' },
  { date: 'Jul 10', strategy: 116.3, benchmark: 108.1, phase: 'Validation' },
  { date: 'Jul 31', strategy: 115.1, benchmark: 106.4, phase: 'Validation' },
  { date: 'Aug 21', strategy: 118.7, benchmark: 109.7, phase: 'Validation' },
  { date: 'Sep 11', strategy: 121.4, benchmark: 111.2, phase: 'Validation' },
  { date: 'Oct 02', strategy: 120.2, benchmark: 110.3, phase: 'Validation' },
  { date: 'Oct 23', strategy: 123.8, benchmark: 112.5, phase: 'Test' },
  { date: 'Nov 03', strategy: 125.1, benchmark: 113.1, phase: 'Test' },
  { date: 'Nov 10', strategy: 124.4, benchmark: 111.9, phase: 'Test' },
  { date: 'Nov 17', strategy: 127.9, benchmark: 114.4, phase: 'Test' },
  { date: 'Nov 24', strategy: 129.2, benchmark: 115.2, phase: 'Test' },
  { date: 'Dec 01', strategy: 131.6, benchmark: 116.1, phase: 'Test' },
]
