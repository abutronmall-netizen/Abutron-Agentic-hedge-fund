import { describe, expect, it } from 'vitest'
import type { ApiResearchRun, ApiSource } from './api'
import { mapAgents, mapRunToReport, mapSources } from './serverResearch'

const source: ApiSource = { source_key: 1, title: 'SEC facts', source_type: 'SEC XBRL', published_at: '2026-02-01', locator: 'Revenue concept', excerpt: '{"value":120}', url: 'https://www.sec.gov/example', content_hash: 'abc123', source_metadata: { simulated: false } }
const run = (overrides: Partial<ApiResearchRun> = {}): ApiResearchRun => ({
  id: 'run_test', ticker: 'NVDA', objective: 'Full company analysis', workspace: 'alpha-lab', created_by: 'tester', as_of: null, status: 'succeeded', provider: 'deterministic', model: 'deterministic-research-v1',
  data_snapshot: 'public_test', report: {}, cost_usd: 0, error: null, created_at: '2026-12-03T00:00:00Z', started_at: null, completed_at: null,
  sources: [source], agents: [], approval: null, ...overrides,
})

describe('persistent research mapping', () => {
  it('preserves source provenance and hashes', () => {
    const mapped = mapSources(run())
    expect(mapped[0]).toMatchObject({ id: 1, title: 'SEC facts', url: 'https://www.sec.gov/example', contentHash: 'abc123' })
  })

  it('maps real public statistics without borrowing demo metrics', () => {
    const report = mapRunToReport(run({ report: {
      name: 'NVIDIA Corporation', price: 190.25, change: 1.2,
      market_stats: { momentum_6m: 0.1234, realized_vol_annual: 0.321 }, macro: { us_10y_yield: 4.25 },
      provider_metadata: { simulated: false },
    } }))
    expect(report.metrics.map((metric) => metric.value)).toEqual(['$190.25', '+12.3%', '32.1%', '4.25%'])
    expect(report.metrics[0].note).not.toContain('Demo')
    expect(report.stance).toBe('Committee complete')
  })

  it('uses sealed public metrics instead of zeroed legacy fallbacks', () => {
    const report = mapRunToReport(run({ report: { name: 'Public issuer', provider_metadata: { simulated: false }, metrics: [{ label: 'LATEST REVENUE', value: '$120.00B', note: 'FY 2025' }] } }))
    expect(report.metrics).toEqual([{ label: 'LATEST REVENUE', value: '$120.00B', note: 'FY 2025' }])
  })

  it('keeps specialist execution status and model identity', () => {
    const agents = mapAgents(run({ agents: [{ role: 'risk', display_name: 'Risk analysis', status: 'running', stance: '', confidence: 0, summary: '', source_ids: [], tool_trace: [], model: 'test-model', input_tokens: 10, output_tokens: 5 }] }))
    expect(agents[0]).toMatchObject({ id: 'risk', status: 'running', model: 'test-model', tool: 'Scenarios & limits' })
  })
})
