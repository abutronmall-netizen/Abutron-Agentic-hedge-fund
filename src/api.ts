import type { BacktestConfig, BacktestResult } from './types'

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') || '/api/v1'

export class ApiError extends Error {
  status: number
  constructor(message: string, status = 0) { super(message); this.status = status }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const apiKey = sessionStorage.getItem('abutron-api-key') || (import.meta.env.VITE_API_KEY as string | undefined) || ''
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(apiKey ? { 'X-API-Key': apiKey } : {}), ...init?.headers },
    })
  } catch {
    throw new ApiError('Research API is unavailable')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new ApiError(body?.detail || `API request failed (${response.status})`, response.status)
  }
  return response.json() as Promise<T>
}

export interface ApiSource {
  source_key: number; title: string; source_type: string; published_at: string; locator: string
  excerpt: string; url: string | null; content_hash: string; source_metadata: Record<string, unknown>
}
export interface ApiAgent {
  role: string; display_name: string; status: string; stance: string; confidence: number; summary: string
  source_ids: number[]; tool_trace: Record<string, unknown>[]; model: string; input_tokens: number; output_tokens: number
}
export interface ApiResearchRun {
  id: string; ticker: string; objective: string; status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  provider: string; model: string; data_snapshot: string; report: Record<string, unknown>; cost_usd: number; error: string | null
  created_at: string; started_at: string | null; completed_at: string | null; sources: ApiSource[]; agents: ApiAgent[]; approval: string | null
}
export interface ApiHealth {
  status: string; version: string; database: string; dataProvider: string; agentProvider: string
  schedulerEnabled: boolean; liveTrading: boolean; paperExecution: string
}
export interface ApiSystemConfig {
  dataProvider: string; agentProvider: string; model: string
  scheduler: { enabled: boolean; timeUtc: string; tickers: string[] }
  capabilities: { liveTrading: boolean; paperTrading: boolean; externalOrderRoute: boolean; realTimeMarketData: boolean }
}
export interface ApiPosition {
  symbol: string; name: string; quantity: number; averagePrice: number; referencePrice: number
  weight: number; dayPnl: number; beta: number; signal: string; tags: string[]
}
export interface ApiScenario { id: string; name: string; description: string; impact: number; cashImpact: number; multiplier: number }
export interface ApiPortfolio {
  nav: number; currency: string; gross: number; net: number; dayPnl: number; positions: ApiPosition[]
  scenarios: ApiScenario[]; data: string; orderRoute: string
}
export interface ApiPaperOrder {
  id: string; symbol: string; side: 'buy' | 'sell'; quantity: number; referencePrice: number; status: string
  reason: string; createdBy: string; approvedBy: string | null; rejectionReason: string | null; demoOnly: boolean
  createdAt: string; approvedAt: string | null; executedAt: string | null
}
export interface ApiRiskPolicy {
  maxDrawdown: number; maxPosition: number; maxDailyLoss: number; minSharpe: number
  requireOos: true; costStress: boolean; demoOnly: true; strategiesPaused: boolean
  version: number; updatedBy: string; updatedAt: string
}
export interface ApiAuditEvent {
  id: number; eventType: string; actor: string; runId: string | null; payload: Record<string, unknown>
  previousHash: string; eventHash: string; createdAt: string
}

export const api = {
  health: () => request<ApiHealth>('/health'),
  config: () => request<ApiSystemConfig>('/system/config'),
  session: () => request<{ actor: string; role: string; workspace: string; liveTrading: boolean }>('/auth/session'),
  listResearch: () => request<ApiResearchRun[]>('/research/runs'),
  getResearch: (id: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}`),
  startResearch: (ticker: string, objective = 'Full company analysis') => request<ApiResearchRun>('/research/runs', { method: 'POST', body: JSON.stringify({ ticker, objective }) }),
  approveResearch: (id: string, decision: 'approved' | 'changes', note: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}/approval`, { method: 'POST', body: JSON.stringify({ decision, note }) }),
  cancelResearch: (id: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST', body: '{}' }),
  runBacktest: (config: BacktestConfig) => request<BacktestResult & { id: string; createdAt: string }>('/backtests', { method: 'POST', body: JSON.stringify({ name: config.name, family: config.family, lookback: config.lookback, threshold: config.threshold, fee_bps: config.feeBps, seed: config.seed }) }),
  listBacktests: () => request<(BacktestResult & { id: string; createdAt: string })[]>('/backtests'),
  portfolio: () => request<ApiPortfolio>('/portfolio/demo'),
  scenarios: (multiplier: number) => request<ApiScenario[]>(`/portfolio/scenarios?multiplier=${multiplier}`),
  paperOrders: () => request<ApiPaperOrder[]>('/paper/orders'),
  createPaperOrder: (symbol: string, side: 'buy' | 'sell', quantity: number) => request<ApiPaperOrder>('/paper/orders', { method: 'POST', body: JSON.stringify({ symbol, side, quantity }) }),
  decidePaperOrder: (id: string, decision: 'approve' | 'reject', reason: string) => request<ApiPaperOrder>(`/paper/orders/${encodeURIComponent(id)}/decision`, { method: 'POST', body: JSON.stringify({ decision, reason }) }),
  riskPolicy: () => request<ApiRiskPolicy>('/risk/policy'),
  saveRiskPolicy: (settings: import('./types').RiskSettings) => request<ApiRiskPolicy>('/risk/policy', { method: 'PUT', body: JSON.stringify(settings) }),
  emergencyStop: () => request<ApiRiskPolicy>('/risk/emergency-stop', { method: 'POST', body: '{}' }),
  resumeDemo: () => request<ApiRiskPolicy>('/risk/resume', { method: 'POST', body: '{}' }),
  auditEvents: () => request<ApiAuditEvent[]>('/audit/events'),
  verifyAudit: () => request<{ valid: boolean; algorithm: string }>('/audit/verify'),
}
