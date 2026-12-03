import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2 } from 'lucide-react'
import { Sidebar } from './components/Sidebar'
import { Topbar } from './components/Topbar'
import { Overview } from './pages/Overview'
import { ResearchDesk } from './pages/ResearchDesk'
import { Portfolio } from './pages/Portfolio'
import { Experiments } from './pages/Experiments'
import { Strategies } from './pages/Strategies'
import { Backtests } from './pages/Backtests'
import { RiskGuard } from './pages/RiskGuard'
import { Activity } from './pages/Activity'
import { initialActivity, initialExperiments } from './data'
import type { ActivityItem, BacktestResult, Experiment, Page, RiskSettings, Strategy } from './types'
import { ExperimentDrawer, StrategyDrawer } from './components/Drawers'
import { RunCycleModal } from './components/RunCycleModal'
import { BacktestModal } from './components/BacktestModal'
import { SearchPalette } from './components/SearchPalette'
import { SettingsModal } from './components/SettingsModal'
import { api } from './api'

const defaultRisk: RiskSettings = { maxDrawdown: 12, maxPosition: 5, maxDailyLoss: 2, minSharpe: 0.8, requireOos: true, costStress: true, demoOnly: true }

function downloadFile(name: string, content: string, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  URL.revokeObjectURL(url)
}

export default function App() {
  const [page, setPage] = useState<Page>('overview')
  const [researchTicker, setResearchTicker] = useState('NVDA')
  const [mobileNav, setMobileNav] = useState(false)
  const [experiments, setExperiments] = useState<Experiment[]>(initialExperiments)
  const [activity, setActivity] = useState<ActivityItem[]>(initialActivity)
  const [selectedStrategy, setSelectedStrategy] = useState<Strategy | null>(null)
  const [selectedExperiment, setSelectedExperiment] = useState<Experiment | null>(null)
  const [runModal, setRunModal] = useState(false)
  const [backtestModal, setBacktestModal] = useState(false)
  const [lastResult, setLastResult] = useState<BacktestResult | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [notificationsOpen, setNotificationsOpen] = useState(false)
  const [session, setSession] = useState<{ actor: string; role: string; workspace: string } | null>(null)
  const [toast, setToast] = useState('')
  const [risk, setRisk] = useState<RiskSettings>(() => {
    try { return JSON.parse(localStorage.getItem('abutron-risk') ?? 'null') ?? defaultRisk } catch { return defaultRisk }
  })

  useEffect(() => { localStorage.setItem('abutron-risk', JSON.stringify(risk)) }, [risk])
  useEffect(() => { api.session().then(setSession).catch(() => { /* Offline fixture identity remains explicit in settings. */ }) }, [])
  useEffect(() => {
    let active = true
    api.listBacktests().then((records) => {
      if (!active || !records.length) return
      setLastResult(records[0])
      setExperiments((items) => [...records.map((record) => ({ id: record.id, name: record.config.name, family: record.config.family, created: 'Persisted', duration: 'API', sharpe: record.test.sharpe, returnPct: record.test.annualReturn, drawdown: record.test.maxDrawdown, result: record.passed ? 'promoted' as const : 'rejected' as const, reason: record.passed ? 'Persistent backtest passed all validation gates' : 'Persistent backtest failed one or more validation gates' })), ...items])
    }).catch(() => { /* Backtest modal exposes the explicit local fallback when used. */ })
    return () => { active = false }
  }, [])
  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => setToast(''), 3200)
    return () => window.clearTimeout(timer)
  }, [toast])
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setSearchOpen((value) => !value) }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [])

  const navigate = (next: Page) => { setPage(next); setMobileNav(false); setSearchOpen(false); setNotificationsOpen(false); window.scrollTo({ top: 0, behavior: 'auto' }) }
  const completeCycle = useCallback((tested: number, promoted: number) => {
    const stamp = Date.now()
    const candidates: Experiment[] = [
      { id: 'EXP–1201', name: 'Atlas Refinement · C49', family: 'Momentum', created: 'Now', duration: '3m 18s', sharpe: 1.38, returnPct: 11.2, drawdown: -6.4, result: 'promoted', reason: 'Passed all validation and risk gates' },
      { id: 'EXP–1200', name: 'Harbor Balance · C49', family: 'Mean reversion', created: 'Now', duration: '4m 02s', sharpe: 1.12, returnPct: 8.7, drawdown: -5.9, result: 'promoted', reason: 'Stable across all test windows' },
      { id: 'EXP–1199', name: 'Drift Adaptive · C49', family: 'Breakout', created: 'Now', duration: '2m 51s', sharpe: 0.96, returnPct: 7.4, drawdown: -7.8, result: 'promoted', reason: 'Promoted to demo research queue' },
      { id: 'EXP–1198', name: 'Northstar Quality · C49', family: 'Momentum', created: 'Now', duration: '3m 37s', sharpe: 0.91, returnPct: 6.9, drawdown: -6.1, result: 'promoted', reason: 'Passed all validation and risk gates' },
      { id: 'EXP–1197', name: 'Signal Weave · C49', family: 'Momentum', created: 'Now', duration: '4m 11s', sharpe: 0.88, returnPct: 6.2, drawdown: -7.3, result: 'promoted', reason: 'Stable across final test windows' },
      { id: 'EXP–1196', name: 'Aster Balance · C49', family: 'Mean reversion', created: 'Now', duration: '2m 46s', sharpe: 0.84, returnPct: 5.8, drawdown: -4.9, result: 'promoted', reason: 'Promoted to demo research queue' },
    ]
    setActivity((items) => [{ id: stamp, type: 'success', title: 'Research cycle #049 complete', detail: `${tested} hypotheses tested · ${promoted} ${promoted === 1 ? 'candidate' : 'candidates'} promoted to demo`, time: 'Now' }, ...items])
    setExperiments((items) => [...candidates.slice(0, promoted), ...items])
  }, [])

  const saveBacktest = (result: BacktestResult) => {
    setLastResult(result)
    setExperiments((items) => [{ id: `EXP–${1202 + items.length}`, name: result.config.name, family: result.config.family, created: 'Now', duration: '0m 54s', sharpe: result.test.sharpe, returnPct: result.test.annualReturn, drawdown: result.test.maxDrawdown, result: result.passed ? 'promoted' : 'rejected', reason: result.passed ? 'Passed all workbench validation gates' : 'One or more validation gates failed' }, ...items])
    setActivity((items) => [{ id: Date.now(), type: result.passed ? 'success' : 'reject', title: `${result.config.name} backtest saved`, detail: `OOS Sharpe ${result.test.sharpe.toFixed(2)} · ${result.passed ? 'All checks passed' : 'Validation gates failed'}`, time: 'Now' }, ...items])
    setBacktestModal(false)
    navigate('backtests')
    setToast(result.id ? `Backtest ${result.id} is persisted in the research ledger` : 'Local-only backtest added to the session ledger')
  }

  const exportCurrent = () => {
    if (page === 'experiments') {
      const rows = ['ID,Strategy,Family,OOS Sharpe,Return %,Max Drawdown %,Outcome', ...experiments.map((item) => `${item.id},"${item.name}",${item.family},${item.sharpe ?? ''},${item.returnPct ?? ''},${item.drawdown ?? ''},${item.result}`)]
      downloadFile('abutron-cycle-048.csv', rows.join('\n'), 'text/csv')
      setToast('Experiment ledger exported as CSV')
    } else if (page === 'activity') {
      downloadFile('abutron-audit-log.txt', activity.map((item) => `${item.time} UTC | ${item.type.toUpperCase()} | ${item.title} | ${item.detail}`).join('\n'))
      setToast('Audit log exported')
    } else {
      downloadFile('abutron-backtest.json', JSON.stringify(lastResult ?? { strategy: 'Momentum Atlas', version: '1.7.2', sharpe: 1.84, annualReturn: 18.6, maxDrawdown: -7.2, data: 'simulated' }, null, 2), 'application/json')
      setToast('Backtest artifact exported')
    }
  }

  return <div className="app-shell">
    <Sidebar page={page} workspace={session?.workspace} actor={session?.actor} role={session?.role} onNavigate={navigate} open={mobileNav} onClose={() => setMobileNav(false)} onSettings={() => setSettingsOpen(true)} />
    <div className="app-main">
      <Topbar page={page} workspace={session?.workspace} onRun={() => setRunModal(true)} onSearch={() => setSearchOpen(true)} onMenu={() => setMobileNav(true)} onActivity={() => navigate('activity')} notificationsOpen={notificationsOpen} onNotifications={() => setNotificationsOpen((value) => !value)} />
      <main>
        {page === 'overview' && <Overview activity={activity} onNavigate={navigate} onStrategy={setSelectedStrategy} onRun={() => setRunModal(true)} />}
        {page === 'research' && <ResearchDesk key={researchTicker} initialTicker={researchTicker} onToast={setToast} />}
        {page === 'portfolio' && <Portfolio onToast={setToast} onReview={(ticker) => { if (ticker === 'AVGO') { setResearchTicker('AVGO'); navigate('research') } else navigate('risk') }} />}
        {page === 'experiments' && <Experiments experiments={experiments} onRun={() => setRunModal(true)} onExport={exportCurrent} onSelect={setSelectedExperiment} />}
        {page === 'strategies' && <Strategies onStrategy={setSelectedStrategy} onNew={() => setBacktestModal(true)} onPolicy={() => navigate('backtests')} />}
        {page === 'backtests' && <Backtests lastResult={lastResult} onNew={() => setBacktestModal(true)} onExport={exportCurrent} onReview={setSelectedStrategy} />}
        {page === 'risk' && <RiskGuard settings={risk} onChange={setRisk} onSave={() => setToast('Risk policy save workflow completed')} onDisable={() => { setActivity((items) => [{ id: Date.now(), type: 'risk', title: 'Demo emergency stop workflow completed', detail: 'See Risk Guard and the persistent audit trail for enforcement state', time: 'Now' }, ...items]); setToast('Emergency stop workflow completed') }} onViewLog={() => navigate('activity')} />}
        {page === 'activity' && <Activity activity={activity} onToast={setToast} />}
      </main>
    </div>
    {selectedStrategy && <StrategyDrawer strategy={selectedStrategy} onClose={() => setSelectedStrategy(null)} onBacktest={() => { setSelectedStrategy(null); setBacktestModal(true) }} onToast={setToast} />}
    {selectedExperiment && <ExperimentDrawer experiment={selectedExperiment} onClose={() => setSelectedExperiment(null)} />}
    {runModal && <RunCycleModal onClose={() => setRunModal(false)} onComplete={completeCycle} onView={() => { setRunModal(false); navigate('experiments') }} />}
    {backtestModal && <BacktestModal onClose={() => setBacktestModal(false)} onSave={saveBacktest} />}
    {searchOpen && <SearchPalette onClose={() => setSearchOpen(false)} onNavigate={navigate} onStrategy={(strategy) => { setSearchOpen(false); setSelectedStrategy(strategy) }} />}
    {settingsOpen && <SettingsModal onClose={() => setSettingsOpen(false)} onSave={() => { setSettingsOpen(false); setToast('Workspace settings saved') }} />}
    {toast && <div className="toast" role="status"><CheckCircle2 size={17} /><span>{toast}</span><button onClick={() => setToast('')}>×</button></div>}
  </div>
}
