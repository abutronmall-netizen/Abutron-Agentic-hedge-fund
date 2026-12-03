import type { ApiAgent, ApiResearchRun } from './api'
import { agentRoles, companyReports, type CompanyReport, type ResearchSource } from './researchData'

export interface DisplayAgent {
  id: string; name: string; short: string; tool: string; stance: string; confidence: number
  sourceIds: number[]; summary: string; status: string; model?: string
}

const stringValue = (value: unknown, fallback: string) => typeof value === 'string' ? value : fallback
const numberValue = (value: unknown, fallback = 0) => typeof value === 'number' && Number.isFinite(value) ? value : fallback

export function mapSources(run: ApiResearchRun): ResearchSource[] {
  return run.sources.map((source) => ({
    id: source.source_key, title: source.title, type: source.source_type.toUpperCase(), date: source.published_at,
    locator: source.locator, excerpt: source.excerpt, url: source.url ?? undefined, contentHash: source.content_hash,
    validTime: source.valid_time, recordedAt: source.recorded_at, cacheStatus: typeof source.source_metadata.cache === 'string' ? source.source_metadata.cache : undefined,
  }))
}

export function mapAgents(run: ApiResearchRun): DisplayAgent[] {
  return run.agents.map((agent: ApiAgent) => {
    const fixture = agentRoles.find((role) => role.id === agent.role)
    return {
      id: agent.role, name: agent.display_name, short: fixture?.short ?? agent.display_name,
      tool: fixture?.tool ?? 'Sealed evidence', stance: agent.stance || 'Pending', confidence: agent.confidence,
      sourceIds: agent.source_ids, summary: agent.summary, status: agent.status, model: agent.model,
    }
  })
}

export function mapRunToReport(run: ApiResearchRun): CompanyReport {
  const fixture = companyReports.find((company) => company.ticker === run.ticker)
  const report = run.report
  const stats = (report.market_stats ?? {}) as Record<string, unknown>
  const macro = (report.macro ?? {}) as Record<string, unknown>
  const agents = mapAgents(run)
  const complete = agents.filter((agent) => agent.status === 'complete')
  const isSimulated = (report.provider_metadata as Record<string, unknown> | undefined)?.simulated !== false
  const fallback: CompanyReport = fixture ?? {
    ticker: run.ticker, name: stringValue(report.name, run.ticker), sector: 'Public equity · Research coverage',
    price: 0, change: 0, stance: 'Needs review', conviction: 0, summary: 'Bounded specialist research is being assembled from the sealed evidence bundle.',
    metrics: [], bull: [], bear: [], sources: [],
  }
  const sealedMetrics = Array.isArray(report.metrics) ? report.metrics.filter((item): item is { label: string; value: string; note: string } => Boolean(item && typeof item === 'object' && typeof (item as Record<string, unknown>).label === 'string' && typeof (item as Record<string, unknown>).value === 'string')).map((item) => ({ label: item.label, value: item.value, note: typeof item.note === 'string' ? item.note : '' })) : []
  const metrics = isSimulated && fixture ? fixture.metrics : sealedMetrics.length ? sealedMetrics : [
    { label: 'LATEST CLOSE', value: `$${numberValue(report.price).toFixed(2)}`, note: 'Stooq · point-in-time snapshot' },
    { label: 'MOMENTUM', value: `${numberValue(stats.momentum_6m) >= 0 ? '+' : ''}${(numberValue(stats.momentum_6m) * 100).toFixed(1)}%`, note: '126-session price change' },
    { label: 'REALIZED VOL', value: `${(numberValue(stats.realized_vol_annual) * 100).toFixed(1)}%`, note: 'Annualized daily returns' },
    { label: 'US 10Y YIELD', value: numberValue(macro.us_10y_yield, 0) ? `${numberValue(macro.us_10y_yield).toFixed(2)}%` : '—', note: 'FRED DGS10 · latest observation' },
  ]
  const supporting = complete.filter((agent) => ['fundamental', 'technical'].includes(agent.id)).slice(0, 2)
  const challenging = complete.filter((agent) => ['risk', 'sentiment'].includes(agent.id)).slice(0, 2)
  return {
    ...fallback,
    name: stringValue(report.name, fallback.name),
    sector: isSimulated ? fallback.sector : 'Public equity · SEC / Stooq / FRED',
    price: numberValue(report.price, fallback.price), change: numberValue(report.change, fallback.change),
    stance: run.status === 'failed' ? 'Run failed' : run.status === 'succeeded' ? (agents.some((agent) => agent.stance === 'Needs review') ? 'Needs review' : 'Committee complete') : 'Research in progress',
    conviction: complete.length ? Math.round(complete.reduce((sum, agent) => sum + agent.confidence, 0) / complete.length) : 0,
    summary: isSimulated && fixture ? fixture.summary : run.status === 'succeeded' ? 'Six bounded specialist workstreams reviewed the sealed public-data bundle. The synthesis is a research aid, not an investment recommendation; inspect disagreement and source coverage below.' : fallback.summary,
    metrics,
    bull: supporting.length ? supporting.map((agent) => agent.summary) : fallback.bull,
    bear: challenging.length ? challenging.map((agent) => agent.summary) : fallback.bear,
    sources: mapSources(run),
  }
}
