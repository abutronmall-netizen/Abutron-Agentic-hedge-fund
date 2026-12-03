import type { BacktestConfig, BacktestResult } from './types'

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') || '/api/v1'

export class ApiError extends Error {
  status: number
  constructor(message: string, status = 0) { super(message); this.status = status }
}

async function rawRequest(path: string, init?: RequestInit): Promise<Response> {
  const apiKey = sessionStorage.getItem('abutron-api-key') || (import.meta.env.VITE_API_KEY as string | undefined) || ''
  const oidcToken = sessionStorage.getItem('abutron-oidc-token') || ''
  const workspace = localStorage.getItem('abutron-workspace') || ''
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(oidcToken ? { Authorization: `Bearer ${oidcToken}` } : apiKey ? { 'X-API-Key': apiKey } : {}), ...(workspace ? { 'X-Workspace': workspace } : {}), ...init?.headers },
    })
  } catch {
    throw new ApiError('Research API is unavailable')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null
    throw new ApiError(body?.detail || `API request failed (${response.status})`, response.status)
  }
  return response
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await rawRequest(path, init)).json() as Promise<T>
}

export interface ApiSource {
  source_key: number; title: string; source_type: string; published_at: string; locator: string
  excerpt: string; url: string | null; content_hash: string; source_metadata: Record<string, unknown>
  valid_time?: string | null; recorded_at?: string
}
export interface ApiAgent {
  role: string; display_name: string; status: string; stance: string; confidence: number; summary: string
  source_ids: number[]; tool_trace: Record<string, unknown>[]; model: string; input_tokens: number; output_tokens: number
}
export interface ApiResearchRun {
  id: string; ticker: string; objective: string; workspace: string; created_by: string; as_of: string | null; status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  provider: string; model: string; data_snapshot: string; report: Record<string, unknown>; cost_usd: number; error: string | null
  created_at: string; started_at: string | null; completed_at: string | null; sources: ApiSource[]; agents: ApiAgent[]; approval: string | null
}
export interface ApiHealth {
  status: string; version: string; database: string; dataProvider: string; agentProvider: string
  schedulerEnabled: boolean; durableWorker: boolean; paperAutomationWorker: boolean; liveTrading: boolean; liveRoutingLocked: boolean; brokerIntegration: boolean; brokerDemoExecutionEnabled: boolean; paperExecution: string
}
export interface ApiSystemConfig {
  dataProvider: string; agentProvider: string; model: string; authMode: string
  scheduler: { enabled: boolean; timeUtc: string; tickers: string[] }
  capabilities: { liveTrading: boolean; paperTrading: boolean; externalOrderRoute: boolean; brokerIntegration: boolean; brokerDemoExecutionEnabled: boolean; liveRoutingLocked: boolean; realTimeMarketData: boolean; durableJobs: boolean; autonomousPaperTrading: boolean; paperAutomationWorker: boolean; brokerDemoConnected: boolean; externalAuditConfigured: boolean; notificationsConfigured: boolean }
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
  reason: string; createdBy: string; approvedBy: string | null; rejectionReason: string | null; automationRunId: string | null; approvalType: 'autonomous-paper' | 'human-admin'; demoOnly: boolean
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

export interface ApiComment { id: number; runId: string; author: string; body: string; createdAt: string }
export interface ApiReviewTask { id: string; runId: string; title: string; description: string; status: string; priority: string; assignee: string; dueDate: string | null; createdBy: string; createdAt: string; updatedAt: string }
export interface ApiNotification { id: number; eventType: string; title: string; body: string; runId: string | null; channel: string; status: string; readAt: string | null; createdAt: string; lastError: string | null }
export interface ApiRunComparison { id: string; name: string; leftRunId: string; rightRunId: string; createdBy: string; createdAt: string; result: { tickers: string[]; snapshots: string[]; costDeltaUsd: number; warning: string; metricChanges: { label: string; left: string | null; right: string | null }[]; agentChanges: { role: string; leftStance: string | null; rightStance: string | null; confidenceDelta: number | null; summaryChanged: boolean }[] } }
export interface ApiAuditExport { id: string; location: string; sha256: string; eventCount: number; chainHead: string; createdAt: string }
export function createBrokerClientOrderId() {
  return `ab-${crypto.randomUUID().replaceAll('-', '').slice(0, 24)}`
}

export interface ApiBrokerCapabilities {
  liveRoutingLocked: boolean
  liveLockReason: string
  demoExecutionEnabled: boolean
  autonomousBrokerRouting: boolean
  submissionWorkflow: string
  platforms: Record<string, { dependencyInstalled: boolean; runtimeReady: boolean; runtimeRequirement: string; demoHost: string; liveHost: string }>
}
export interface ApiBrokerAccount {
  id: string; alias: string; broker: 'fp_markets' | 'ic_markets'; platform: 'mt5' | 'ctrader'; environment: 'demo' | 'live'
  server: string; credentialSecretRef: string; missingCredentialKeys: string[]; symbolMap: Record<string, string>
  maxOrderVolumeLots: number; maxOrderNotional: number; maxDailyOrders: number; routingEnabled: boolean; configuredRoutingFlag: boolean
  status: string; connected: boolean; lastError: string | null
  lastSnapshot: { accountId: string; server: string; currency: string; balance: number | null } | null
  lastCheckedAt: string | null; version: number; liveRoutingLocked: boolean
}
export interface ApiBrokerOrder {
  id: string; accountId: string; accountVersion: number; clientOrderId: string; symbol: string; side: 'buy' | 'sell'; volumeLots: number
  environment: 'demo' | 'live'; status: string; referencePrice: number | null; estimatedNotional: number | null; notionalCurrency: string
  riskSnapshot: Record<string, unknown>; brokerOrderId: string | null; executionPrice: number | null; executedVolumeLots: number | null
  submissionAttempted: boolean; externalOrderSent: boolean | null; liveOrderSent: boolean; error: string | null; createdBy: string; createdAt: string; submittedAt: string | null
}
export interface ApiBrokerAccountInput {
  alias: string; broker: 'fp_markets' | 'ic_markets'; platform: 'mt5' | 'ctrader'; environment: 'demo' | 'live'; server: string
  credentialSecretRef: string; symbolMap: Record<string, string>; maxOrderVolumeLots: number; maxOrderNotional: number; maxDailyOrders: number
}

export interface ApiAutomationPolicyInput {
  enabled: boolean; strategy: 'momentum' | 'mean_reversion'; symbols: ('NVDA' | 'MSFT' | 'AVGO')[]
  maxOrderNotional: number; maxTradesPerDay: number; intervalSeconds: number
}
export interface ApiAutomationPolicy extends ApiAutomationPolicyInput {
  workspace: string; nextRunAt: string; leaseActive: boolean; lastError: string | null; version: number; updatedBy: string; updatedAt: string
  workerAvailable: boolean; signalSource: string; executionScope: 'internal-paper-simulation'; brokerDemoConnected: false; liveTrading: false
}
export interface ApiAutomationDecision {
  symbol: string; signal: 'buy' | 'sell' | 'hold' | 'blocked'; status: string; reason: string
  orderId?: string; quantity?: number; referencePrice?: number; notional?: number; dayChangePct?: number; externalOrderSent: false
}
export interface ApiAutomationRun {
  id: string; workspace: string; policyVersion: number; trigger: 'manual' | 'scheduled'; strategy: string; status: string
  decisions: ApiAutomationDecision[]; orderIds: string[]; actor: string; error: string | null; externalOrderSent: false
  createdAt: string; completedAt: string | null
}

export const api = {
  health: () => request<ApiHealth>('/health'),
  config: () => request<ApiSystemConfig>('/system/config'),
  session: () => request<{ actor: string; role: string; workspace: string; authMode: string; liveTrading: boolean }>('/auth/session'),
  listResearch: () => request<ApiResearchRun[]>('/research/runs'),
  getResearch: (id: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}`),
  startResearch: (ticker: string, objective = 'Full company analysis', asOf?: string) => request<ApiResearchRun>('/research/runs', { method: 'POST', body: JSON.stringify({ ticker, objective, as_of: asOf || null }) }),
  comments: (id: string) => request<ApiComment[]>(`/research/runs/${encodeURIComponent(id)}/comments`),
  addComment: (id: string, body: string) => request<ApiComment>(`/research/runs/${encodeURIComponent(id)}/comments`, { method: 'POST', body: JSON.stringify({ body }) }),
  reviewTasks: (runId?: string) => request<ApiReviewTask[]>(`/review/tasks${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`),
  createReviewTask: (runId: string, input: { title: string; description: string; assignee: string; priority: string; due_date?: string }) => request<ApiReviewTask>(`/research/runs/${encodeURIComponent(runId)}/tasks`, { method: 'POST', body: JSON.stringify(input) }),
  updateReviewTask: (id: string, taskStatus: string) => request<ApiReviewTask>(`/review/tasks/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ status: taskStatus }) }),
  saveComparison: (name: string, leftRunId: string, rightRunId: string) => request<ApiRunComparison>('/research/comparisons', { method: 'POST', body: JSON.stringify({ name, left_run_id: leftRunId, right_run_id: rightRunId }) }),
  comparisons: () => request<ApiRunComparison[]>('/research/comparisons'),
  notifications: () => request<ApiNotification[]>('/notifications'),
  readNotification: (id: number) => request<ApiNotification>(`/notifications/${id}/read`, { method: 'POST', body: '{}' }),
  icPack: async (id: string) => (await rawRequest(`/research/runs/${encodeURIComponent(id)}/ic-pack.pdf`)).blob(),
  approveResearch: (id: string, decision: 'approved' | 'changes', note: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}/approval`, { method: 'POST', body: JSON.stringify({ decision, note }) }),
  cancelResearch: (id: string) => request<ApiResearchRun>(`/research/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST', body: '{}' }),
  runBacktest: (config: BacktestConfig) => request<BacktestResult & { id: string; createdAt: string }>('/backtests', { method: 'POST', body: JSON.stringify({ name: config.name, family: config.family, lookback: config.lookback, threshold: config.threshold, fee_bps: config.feeBps, seed: config.seed }) }),
  listBacktests: () => request<(BacktestResult & { id: string; createdAt: string })[]>('/backtests'),
  portfolio: () => request<ApiPortfolio>('/portfolio/demo'),
  scenarios: (multiplier: number) => request<ApiScenario[]>(`/portfolio/scenarios?multiplier=${multiplier}`),
  paperOrders: () => request<ApiPaperOrder[]>('/paper/orders'),
  createPaperOrder: (symbol: string, side: 'buy' | 'sell', quantity: number) => request<ApiPaperOrder>('/paper/orders', { method: 'POST', body: JSON.stringify({ symbol, side, quantity }) }),
  decidePaperOrder: (id: string, decision: 'approve' | 'reject', reason: string) => request<ApiPaperOrder>(`/paper/orders/${encodeURIComponent(id)}/decision`, { method: 'POST', body: JSON.stringify({ decision, reason }) }),
  paperAutomationPolicy: () => request<ApiAutomationPolicy>('/paper/automation/policy'),
  savePaperAutomationPolicy: (input: ApiAutomationPolicyInput) => request<ApiAutomationPolicy>('/paper/automation/policy', { method: 'PUT', body: JSON.stringify(input) }),
  stopPaperAutomation: () => request<ApiAutomationPolicy>('/paper/automation/stop', { method: 'POST', body: '{}' }),
  runPaperAutomation: () => request<ApiAutomationRun>('/paper/automation/run', { method: 'POST', body: '{}' }),
  paperAutomationRuns: () => request<ApiAutomationRun[]>('/paper/automation/runs'),
  brokerCapabilities: () => request<ApiBrokerCapabilities>('/brokers/capabilities'),
  brokerAccounts: () => request<ApiBrokerAccount[]>('/brokers/accounts'),
  createBrokerAccount: (input: ApiBrokerAccountInput) => request<ApiBrokerAccount>('/brokers/accounts', { method: 'POST', body: JSON.stringify(input) }),
  checkBrokerConnection: (id: string) => request<ApiBrokerAccount>(`/brokers/accounts/${encodeURIComponent(id)}/check`, { method: 'POST', body: '{}' }),
  setBrokerRouting: (id: string, enabled: boolean) => request<ApiBrokerAccount>(`/brokers/accounts/${encodeURIComponent(id)}/routing`, { method: 'POST', body: JSON.stringify({ enabled }) }),
  brokerOrders: () => request<ApiBrokerOrder[]>('/brokers/orders'),
  validateBrokerOrder: (accountId: string, input: { clientOrderId: string; symbol: string; side: 'buy' | 'sell'; volumeLots: number }) => request<ApiBrokerOrder>(`/brokers/accounts/${encodeURIComponent(accountId)}/orders/validate`, { method: 'POST', body: JSON.stringify(input) }),
  submitBrokerOrder: (id: string, confirmation: string) => request<ApiBrokerOrder>(`/brokers/orders/${encodeURIComponent(id)}/submit`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  reconcileBrokerOrder: (id: string) => request<ApiBrokerOrder>(`/brokers/orders/${encodeURIComponent(id)}/reconcile`, { method: 'POST', body: '{}' }),
  riskPolicy: () => request<ApiRiskPolicy>('/risk/policy'),
  saveRiskPolicy: (settings: import('./types').RiskSettings) => request<ApiRiskPolicy>('/risk/policy', { method: 'PUT', body: JSON.stringify(settings) }),
  emergencyStop: () => request<ApiRiskPolicy>('/risk/emergency-stop', { method: 'POST', body: '{}' }),
  resumeDemo: () => request<ApiRiskPolicy>('/risk/resume', { method: 'POST', body: '{}' }),
  auditEvents: () => request<ApiAuditEvent[]>('/audit/events'),
  verifyAudit: () => request<{ valid: boolean; algorithm: string }>('/audit/verify'),
  exportAudit: () => request<ApiAuditExport>('/audit/exports', { method: 'POST', body: '{}' }),
}
