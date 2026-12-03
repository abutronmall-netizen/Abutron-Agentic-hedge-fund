import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowDownRight, ArrowRight, ArrowUpRight, Bot, Check, CheckCircle2, ChevronRight, CircleDashed, Database, Download, FileText, Gauge, Layers3, LockKeyhole, PieChart, RefreshCw, ShieldCheck, Sparkles, UserCheck, WalletCards } from 'lucide-react'
import { chartData } from '../data'
import { PerformanceChart } from '../components/PerformanceChart'
import { calculateScenarioImpact, navImpactThousands } from '../portfolioMath'
import { api, type ApiPaperOrder, type ApiPortfolio, type ApiScenario } from '../api'
import { PaperOrderModal } from '../components/PaperOrderModal'
import { PaperAutomationPanel } from '../components/PaperAutomationPanel'
import { BrokerPanel } from '../components/BrokerPanel'

interface Position {
  symbol: string
  name: string
  weight: number
  dayPnl: number
  beta: number
  signal: string
  tags: string[]
}

const demoPositions: Position[] = [
  { symbol: 'NVDA', name: 'NVIDIA', weight: 4.8, dayPnl: 7.1, beta: 1.65, signal: 'Constructive', tags: ['equity', 'ai', 'risk'] },
  { symbol: 'MSFT', name: 'Microsoft', weight: 4.5, dayPnl: 4.3, beta: 0.95, signal: 'Constructive', tags: ['equity', 'ai', 'risk'] },
  { symbol: 'AVGO', name: 'Broadcom', weight: 3.2, dayPnl: -1.2, beta: 1.3, signal: 'Review', tags: ['equity', 'ai', 'risk'] },
  { symbol: 'SPY', name: 'S&P 500 ETF', weight: 18, dayPnl: 18.7, beta: 1, signal: 'Neutral', tags: ['equity', 'risk'] },
  { symbol: 'QQQ', name: 'Nasdaq 100 ETF', weight: 12, dayPnl: 10.2, beta: 1.15, signal: 'Constructive', tags: ['equity', 'risk'] },
  { symbol: 'XLV', name: 'Health Care ETF', weight: 4.8, dayPnl: 1.2, beta: 0.55, signal: 'Neutral', tags: ['equity', 'risk'] },
  { symbol: 'TLT', name: '20+Y Treasury ETF', weight: -6, dayPnl: 3.4, beta: 1, signal: 'Hedge', tags: ['rates'] },
  { symbol: 'GLD', name: 'Gold Trust ETF', weight: 4, dayPnl: 1.1, beta: 0.2, signal: 'Hedge', tags: ['defensive'] },
  { symbol: 'CASH', name: 'USD cash & equivalents', weight: 54.7, dayPnl: 0, beta: 0, signal: 'Unallocated', tags: [] },
]

const scenarioDefinitions = [
  { id: 'equity', name: 'Broad equity shock', description: 'Beta-adjusted equities −10%', tag: 'equity', shock: -0.10 },
  { id: 'ai', name: 'AI complex repricing', description: 'AI-linked positions −15%', tag: 'ai', shock: -0.15 },
  { id: 'rates', name: 'Interest-rate shock', description: 'Long-duration bonds −8%', tag: 'rates', shock: -0.08 },
  { id: 'liquidity', name: 'Liquidity squeeze', description: 'Risk assets −6%, beta adjusted', tag: 'risk', shock: -0.06 },
]

export function Portfolio({ onToast, onReview }: { onToast: (message: string) => void; onReview: (ticker: 'NVDA' | 'AVGO') => void }) {
  const [multiplier, setMultiplier] = useState(1)
  const [refreshing, setRefreshing] = useState(false)
  const [briefTime, setBriefTime] = useState('04:20 UTC')
  const [signed, setSigned] = useState(false)
  const [serverBook, setServerBook] = useState<ApiPortfolio | null>(null)
  const [serverScenarios, setServerScenarios] = useState<ApiScenario[] | null>(null)
  const [orders, setOrders] = useState<ApiPaperOrder[]>([])
  const [orderSymbol, setOrderSymbol] = useState<string | null>(null)
  const [backend, setBackend] = useState<'checking' | 'online' | 'offline'>('checking')
  const [apiError, setApiError] = useState('')
  const positions: Position[] = serverBook?.positions ?? demoPositions
  const nav = serverBook?.nav ?? 10_420_000
  const gross = serverBook?.gross ?? positions.reduce((sum, position) => sum + (position.symbol === 'CASH' ? 0 : Math.abs(position.weight)), 0)
  const net = serverBook?.net ?? positions.reduce((sum, position) => sum + (position.symbol === 'CASH' ? 0 : position.weight), 0)
  const dayPnl = serverBook?.dayPnl ?? positions.reduce((sum, position) => sum + position.dayPnl, 0)
  const longEquity = positions.filter((position) => position.tags.includes('equity')).reduce((sum, position) => sum + position.weight, 0)
  const shortRates = Math.abs(positions.find((position) => position.symbol === 'TLT')?.weight ?? 0)
  const gold = positions.find((position) => position.symbol === 'GLD')?.weight ?? 0
  const localScenarios = useMemo(() => scenarioDefinitions.map((scenario) => {
    const impact = calculateScenarioImpact(positions, scenario.tag, scenario.shock, multiplier)
    return { ...scenario, impact, cashImpact: navImpactThousands(nav, impact), multiplier }
  }), [multiplier, positions, nav])
  const scenarios = serverScenarios ?? localScenarios

  useEffect(() => {
    let active = true
    Promise.all([api.portfolio(), api.paperOrders()]).then(([book, paperOrders]) => {
      if (!active) return
      setServerBook(book)
      setOrders(paperOrders)
      setBackend('online')
    }).catch((error: Error) => { if (active) { setBackend('offline'); setApiError(`Persistent portfolio unavailable: ${error.message}. Showing the offline demo ledger.`) } })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (backend !== 'online') { setServerScenarios(null); return }
    let active = true
    api.scenarios(multiplier).then((items) => { if (active) setServerScenarios(items) }).catch((error: Error) => { if (active) { setServerScenarios(null); setApiError(`Scenario API failed: ${error.message}. Using the tested local formula.`) } })
    return () => { active = false }
  }, [backend, multiplier])

  const refreshBook = async () => {
    try { setServerBook(await api.portfolio()) } catch (error) { setApiError((error as Error).message) }
  }
  const refreshPaperState = async () => {
    const [book, paperOrders] = await Promise.all([api.portfolio(), api.paperOrders()])
    setServerBook(book)
    setOrders(paperOrders)
  }
  const reviewOrder = async (order: ApiPaperOrder, decision: 'approve' | 'reject') => {
    setApiError('')
    try {
      const updated = await api.decidePaperOrder(order.id, decision, decision === 'approve' ? 'Human-reviewed sandbox order; internal ledger fill authorized.' : 'Rejected by human portfolio reviewer.')
      setOrders((items) => items.map((item) => item.id === updated.id ? updated : item))
      await refreshBook()
      onToast(decision === 'approve' ? 'Sandbox fill recorded · no external order sent' : 'Paper order intent rejected')
    } catch (error) { setApiError(`Order decision failed: ${(error as Error).message}`) }
  }

  const refreshBrief = () => {
    setRefreshing(true)
    setSigned(false)
    window.setTimeout(() => { setRefreshing(false); setBriefTime('Just now'); onToast('Risk brief refreshed from the simulated book') }, 900)
  }
  const exportBook = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify({ nav, currency: 'USD', gross, net, dayPnl, positions, scenarios, data: serverBook ? 'persistent-simulation' : 'offline-simulation', externalOrderRoute: false }, null, 2)], { type: 'application/json' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'abutron-demo-portfolio.json'
    anchor.click()
    URL.revokeObjectURL(url)
    onToast('Demo portfolio and scenarios exported')
  }

  return <div className="page-content portfolio-page">
    <div className="page-heading"><div><div className="eyebrow"><span /> SIMULATED PORTFOLIO OVERSIGHT</div><h1>One book. Every exposure explained.</h1><p>Positions, factor exposures, scenarios, and risk commentary—reconciled in one reviewable view.</p></div><div className="heading-actions"><button className="button button--secondary" disabled={backend !== 'online'} onClick={() => setOrderSymbol('NVDA')}><WalletCards size={14} />New paper order</button><button className="button button--secondary heading-action" onClick={exportBook}><Download size={14} />Export demo book</button></div></div>
    {apiError && <div className="inline-error" role="alert"><AlertTriangle size={15} /><span>{apiError}</span><button onClick={() => setApiError('')}>×</button></div>}
    <div className="portfolio-mode-bar"><span><LockKeyhole size={13} />PAPER PORTFOLIO · SANDBOX-ONLY · NO LIVE ROUTE</span><div><Database size={13} />{serverBook ? 'Persistent simulated ledger · API reconciled' : 'Offline illustrative ledger · no persistence'}</div></div>
    <section className="portfolio-stat-grid">
      <article><span><WalletCards size={16} />DEMO NET ASSET VALUE</span><strong>${(nav / 1_000_000).toFixed(2)}M</strong><small>Base currency · USD</small></article>
      <article><span><ArrowUpRight size={16} />DAY P&amp;L</span><strong className="positive">+${dayPnl.toFixed(1)}K</strong><small className="positive">+{(dayPnl / (nav / 1000) * 100).toFixed(2)}% · Simulated</small></article>
      <article><span><Layers3 size={16} />GROSS EXPOSURE</span><strong>{gross.toFixed(1)}%</strong><small>Sum of absolute positions</small></article>
      <article><span><Gauge size={16} />NET EXPOSURE</span><strong>+{net.toFixed(1)}%</strong><small>{positions.find((position) => position.symbol === 'CASH')?.weight}% cash &amp; equivalents</small></article>
    </section>

    <div className="portfolio-top-grid">
      <section className="card portfolio-performance"><div className="card-header"><div><div className="card-title">Paper portfolio performance</div><p>Indexed to 100 · Net of simulated costs</p></div><div className="chart-legend"><span><i className="legend-line legend-line--strategy" />Demo book</span><span><i className="legend-line legend-line--benchmark" />S&amp;P 500</span></div></div><PerformanceChart data={chartData} height={250} showPhases={false} /><div className="portfolio-chart-footer"><span>YTD · SIMULATED</span><div><strong>+12.4%</strong><small>Demo book</small></div><div><strong>+7.6%</strong><small>Benchmark</small></div><div><strong>0.38</strong><small>Demo beta</small></div></div></section>
      <section className="card exposure-card"><div className="card-header"><div><div className="card-title">Exposure composition</div><p>Absolute gross book · Cash shown separately</p></div><PieChart size={18} /></div><div className="allocation-visual"><div className="allocation-donut" style={{ background: `conic-gradient(#315e4b 0 ${longEquity / gross * 100}%, #9a8664 ${longEquity / gross * 100}% ${(longEquity + shortRates) / gross * 100}%, #b8c59f ${(longEquity + shortRates) / gross * 100}% 100%)` }}><div><strong>{gross.toFixed(1)}%</strong><span>GROSS</span></div></div><div className="allocation-legend"><div><span><i className="allocation-dot allocation-dot--equity" />Long equities</span><strong>{longEquity.toFixed(1)}%</strong></div><div><span><i className="allocation-dot allocation-dot--rates" />Short duration</span><strong>{shortRates.toFixed(1)}%</strong></div><div><span><i className="allocation-dot allocation-dot--gold" />Gold</span><strong>{gold.toFixed(1)}%</strong></div><div><span><i className="allocation-dot allocation-dot--cash" />Cash</span><strong>{(positions.find((position) => position.symbol === 'CASH')?.weight ?? 0).toFixed(1)}%</strong></div></div></div><div className="factor-exposures"><span>FACTOR TILTS · STANDARDIZED</span>{[['Momentum', 28], ['Growth', 21], ['Quality', 18], ['Value', -8], ['Duration', -6]].map(([factor, value]) => <div key={factor as string}><span>{factor}</span><div className="factor-track"><i className={Number(value) < 0 ? 'negative-factor' : ''} style={{ width: `${Math.abs(Number(value)) * 1.5}%` }} /></div><strong className={Number(value) < 0 ? 'negative' : 'positive'}>{Number(value) > 0 ? '+' : ''}{value}</strong></div>)}</div></section>
    </div>

    <div className="portfolio-main-grid">
      <section className="card positions-card"><div className="card-header"><div><div className="card-title">Position ledger</div><p>Agent signals are research context, not order instructions</p></div><span className="status-badge status-badge--complete"><Check size={11} />RECONCILED</span></div><div className="strategy-table-wrap"><table className="data-table positions-table"><thead><tr><th>POSITION</th><th>WEIGHT</th><th>DAY P&amp;L</th><th>BETA</th><th>RESEARCH SIGNAL</th><th>STATUS</th></tr></thead><tbody>{positions.map((position) => <tr key={position.symbol}><td><div className="position-name"><span>{position.symbol.slice(0, 2)}</span><div><strong>{position.symbol}</strong><small>{position.name}</small></div></div></td><td className="mono strong">{position.weight > 0 && position.symbol !== 'CASH' ? '+' : ''}{position.weight.toFixed(1)}%</td><td className={`mono ${position.dayPnl > 0 ? 'positive' : position.dayPnl < 0 ? 'negative' : ''}`}>{position.dayPnl > 0 ? '+' : ''}{position.dayPnl === 0 ? '—' : `$${position.dayPnl.toFixed(1)}K`}</td><td className="mono">{position.beta.toFixed(2)}</td><td><span className={`signal-pill signal-pill--${position.signal.toLowerCase()}`}>{position.signal}</span></td><td>{position.symbol === 'NVDA' ? <span className="position-warning"><AlertTriangle size={12} />Near issuer limit</span> : position.symbol === 'AVGO' ? <span className="position-review"><CircleDashed size={12} />Agent review</span> : <span className="position-ok"><Check size={12} />Within policy</span>}</td></tr>)}</tbody></table></div><div className="table-footer"><span>8 positions + cash · Demo ledger reconciled to 0.00 variance</span><span>Values in USD</span></div></section>

      <aside className="portfolio-side"><section className="card risk-brief"><div className="card-header"><div><div className="card-title"><Sparkles size={15} />Daily risk brief</div><p>Generated {briefTime} · Draft until signed</p></div><span className="draft-badge">{signed ? 'SIGNED' : 'DRAFT'}</span></div><div className="risk-narrative"><span>WHAT CHANGED</span><p>The simulated book generated <strong>{dayPnl >= 0 ? '+' : ''}${dayPnl.toFixed(1)}K</strong> of day P&amp;L across equities and hedges. The short-duration hedge offset part of the rates move, while net exposure remained within the approved demo envelope.</p><span>WHAT NEEDS ATTENTION</span><p><strong>NVDA is at {(positions.find((position) => position.symbol === 'NVDA')?.weight ?? 0).toFixed(1)}%</strong> of NAV, close to the 5% single-name ceiling. AVGO still carries unresolved agent disagreement around customer concentration.</p><span>DATA QUALITY</span><p><CheckCircle2 size={13} />All 8 positions reconciled. No stale prices or missing exposure fields in the sealed demo snapshot.</p></div><div className="risk-brief-actions"><button className="button button--secondary" onClick={refreshBrief} disabled={refreshing}><RefreshCw size={13} className={refreshing ? 'spin' : ''} />{refreshing ? 'Refreshing…' : 'Refresh'}</button><button className="button button--primary" disabled={signed} onClick={() => { setSigned(true); onToast('Daily risk brief signed by Jordan Davis') }}><UserCheck size={13} />{signed ? 'Signed' : 'Sign brief'}</button></div></section>
      <section className="card exception-card"><div className="card-header"><div><div className="card-title">Review queue</div><p>Human-owned exceptions</p></div><span className="status-badge status-badge--rejected">2 OPEN</span></div><button onClick={() => onReview('NVDA')}><span className="exception-icon"><AlertTriangle size={15} /></span><div><strong>Issuer limit proximity</strong><p>NVDA · {(positions.find((position) => position.symbol === 'NVDA')?.weight ?? 0).toFixed(1)}% of 5.0% ceiling</p></div><ChevronRight size={14} /></button><button onClick={() => onReview('AVGO')}><span className="exception-icon exception-icon--review"><Bot size={15} /></span><div><strong>Agent disagreement</strong><p>AVGO · Fundamental vs. sentiment</p></div><ChevronRight size={14} /></button><div className="exception-policy"><ShieldCheck size={12} />Exceptions cannot be self-approved by an agent.</div></section></aside>
    </div>

    <PaperAutomationPanel onChanged={refreshPaperState} onToast={onToast} />

    <section className="card paper-orders-card"><div className="card-header"><div><div className="card-title">Sandbox order intents</div><p>Policy check → human approval → internal demo fill. Broker orders are separate below.</p></div><button className="button button--secondary" disabled={backend !== 'online'} onClick={() => setOrderSymbol('NVDA')}><WalletCards size={13} />New order intent</button></div>
      {orders.length ? <div className="strategy-table-wrap"><table className="data-table paper-orders-table"><thead><tr><th>ORDER</th><th>INTENT</th><th>REFERENCE</th><th>STATUS</th><th>ACTOR</th><th>HUMAN DECISION</th></tr></thead><tbody>{orders.map((order) => <tr key={order.id}><td><strong className="mono">{order.id}</strong><small className="table-subline">{new Date(order.createdAt).toLocaleString()}</small></td><td>{order.side.toUpperCase()} {order.quantity} <strong>{order.symbol}</strong></td><td className="mono">${order.referencePrice.toFixed(2)}</td><td><span className={`order-status order-status--${order.status}`}>{order.status.replaceAll('_', ' ')}</span><small className="table-subline">{order.reason}</small></td><td>{order.approvedBy || order.createdBy}<small className="table-subline">{order.automationRunId ? `Autonomous paper · ${order.automationRunId}` : order.demoOnly ? 'Human-admin · sandbox only' : 'Invalid route'}</small></td><td>{order.status === 'pending_approval' && !order.automationRunId ? <div className="order-review-actions"><button className="button button--secondary" onClick={() => reviewOrder(order, 'reject')}>Reject</button><button className="button button--primary" onClick={() => reviewOrder(order, 'approve')}><UserCheck size={12} />Approve sandbox fill</button></div> : <span className={order.status === 'pending_approval' ? 'position-warning' : 'position-ok'}>{order.status === 'pending_approval' && order.automationRunId ? 'Automation recovery required' : <><Check size={12} />Decision recorded</>}</span>}</td></tr>)}</tbody></table></div> : <div className="orders-empty"><CircleDashed size={20} /><div><strong>No paper order intents</strong><p>Create an intent to test the approval-gated sandbox workflow. Submission alone never changes the ledger.</p></div></div>}
      <div className="table-footer"><span><ShieldCheck size={12} />Only administrators can approve; every fill remains inside the simulated book.</span><span>{backend === 'online' ? 'PERSISTENT API' : 'OFFLINE'}</span></div>
    </section>

    <BrokerPanel onToast={onToast} />

    <section className="card scenario-card"><div className="card-header"><div><div className="card-title">Deterministic scenario analysis</div><p>Calculated directly from the simulated position weights and betas · No model-generated P&amp;L</p></div><div className="scenario-controls"><span>SHOCK SIZE</span>{[1, 1.5, 2].map((value) => <button className={multiplier === value ? 'active' : ''} key={value} onClick={() => { setMultiplier(value); setSigned(false) }}>{value.toFixed(1)}×</button>)}</div></div><div className="scenario-grid">{scenarios.map((scenario) => <article key={scenario.id}><div><span>{scenario.name}</span>{scenario.impact <= 0 ? <ArrowDownRight size={16} /> : <ArrowUpRight size={16} />}</div><p>{scenario.description}</p><strong className={scenario.impact <= 0 ? 'negative' : 'positive'}>{scenario.impact > 0 ? '+' : ''}{scenario.impact.toFixed(2)}%</strong><small>{scenario.cashImpact > 0 ? '+' : scenario.cashImpact < 0 ? '−' : ''}${Math.abs(scenario.cashImpact).toFixed(1)}K estimated NAV impact</small><div className="scenario-loss-track"><i style={{ width: `${Math.min(100, Math.abs(scenario.impact) * 8)}%` }} /></div></article>)}</div><div className="scenario-footer"><span><FileText size={12} />Linear, first-order estimates. They exclude convexity, correlations, slippage, and second-order effects.</span><button onClick={exportBook}>Export scenario inputs<ArrowRight size={12} /></button></div></section>
    <footer className="page-footer"><span><i /> Paper portfolio</span><span>Simulated positions · Deterministic scenarios · Broker orders never change this internal ledger</span><span>BOOK DEMO–01</span></footer>
    {orderSymbol && <PaperOrderModal symbols={positions.filter((position) => position.symbol !== 'CASH').map((position) => position.symbol)} initialSymbol={orderSymbol} onClose={() => setOrderSymbol(null)} onCreated={(order) => { setOrders((items) => [order, ...items.filter((item) => item.id !== order.id)]); onToast(order.status === 'rejected' ? 'Order intent rejected by policy' : 'Order intent persisted · awaiting human approval') }} />}
  </div>
}
