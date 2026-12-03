import { useEffect, useState } from 'react'
import { AlertTriangle, Bot, Check, Clock3, Database, LockKeyhole, Play, ShieldCheck, Square } from 'lucide-react'
import { api, type ApiAutomationPolicy, type ApiAutomationRun } from '../api'

const symbolOptions = ['NVDA', 'MSFT', 'AVGO'] as const

export function PaperAutomationPanel({ onChanged, onToast }: { onChanged: () => Promise<void>; onToast: (message: string) => void }) {
  const [policy, setPolicy] = useState<ApiAutomationPolicy | null>(null)
  const [runs, setRuns] = useState<ApiAutomationRun[]>([])
  const [strategy, setStrategy] = useState<'momentum' | 'mean_reversion'>('momentum')
  const [symbols, setSymbols] = useState<string[]>([...symbolOptions])
  const [maxOrderNotional, setMaxOrderNotional] = useState(250)
  const [maxTradesPerDay, setMaxTradesPerDay] = useState(2)
  const [intervalSeconds, setIntervalSeconds] = useState(300)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const applyPolicy = (value: ApiAutomationPolicy) => {
    setPolicy(value)
    setStrategy(value.strategy)
    setSymbols(value.symbols)
    setMaxOrderNotional(value.maxOrderNotional)
    setMaxTradesPerDay(value.maxTradesPerDay)
    setIntervalSeconds(value.intervalSeconds)
  }

  const refreshRuns = async () => {
    const [latestPolicy, latestRuns] = await Promise.all([api.paperAutomationPolicy(), api.paperAutomationRuns()])
    setPolicy(latestPolicy)
    setRuns(latestRuns)
  }

  useEffect(() => {
    let active = true
    Promise.all([api.paperAutomationPolicy(), api.paperAutomationRuns()]).then(([latestPolicy, latestRuns]) => {
      if (!active) return
      applyPolicy(latestPolicy)
      setRuns(latestRuns)
    }).catch((reason: Error) => { if (active) setError(`Paper automation is unavailable: ${reason.message}`) })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!policy?.enabled || !policy.workerAvailable) return
    const timer = window.setInterval(() => { refreshRuns().catch(() => undefined) }, 5000)
    return () => window.clearInterval(timer)
  }, [policy?.enabled, policy?.workerAvailable])

  const save = async (enabled: boolean) => {
    setBusy(true)
    setError('')
    try {
      const updated = await api.savePaperAutomationPolicy({ enabled, strategy, symbols: symbols as ApiAutomationPolicy['symbols'], maxOrderNotional, maxTradesPerDay, intervalSeconds })
      applyPolicy(updated)
      await refreshRuns()
      onToast(enabled ? 'Autonomous internal paper trading enabled · no broker orders' : 'Paper automation settings saved · automation remains disabled')
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  const runNow = async () => {
    setBusy(true)
    setError('')
    try {
      const run = await api.runPaperAutomation()
      await refreshRuns()
      await onChanged()
      const fills = run.decisions.filter((decision) => decision.status === 'executed_sandbox').length
      onToast(run.status === 'failed' ? `Paper cycle failed: ${run.error}` : `${fills} internal sandbox fill${fills === 1 ? '' : 's'} · no external order sent`)
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  const stop = async () => {
    setBusy(true)
    setError('')
    try {
      setPolicy(await api.stopPaperAutomation())
      await refreshRuns()
      onToast('Autonomous paper trading stopped · manual order controls unchanged')
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  const latest = runs[0]
  return <section className="card automation-panel" aria-label="Autonomous paper trading">
    <div className="card-header automation-heading"><div><div className="card-title"><Bot size={17} />Autonomous paper trading</div><p>Fixture signals → policy checks → internal sandbox fills. This path uses no broker credentials or external orders.</p></div><span className={`automation-state ${policy?.enabled ? 'automation-state--on' : ''}`}><i />{policy?.enabled ? 'ENABLED · PAPER ONLY' : 'DISABLED'}</span></div>
    <div className="automation-boundary"><span><LockKeyhole size={14} />INTERNAL SIMULATION</span><strong>FP Markets / IC Markets: not connected</strong><small>{policy?.workerAvailable ? 'Scheduled worker available' : 'Manual cycles only in this deployment'} · Signal source: {policy?.signalSource ?? 'illustrative fixture data'}</small></div>
    {error && <div className="inline-error" role="alert"><AlertTriangle size={14} /><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss automation error">×</button></div>}
    <div className="automation-layout">
      <div className="automation-controls">
        <div className="automation-form-grid">
          <label>Fixture strategy<select aria-label="Automation strategy" value={strategy} onChange={(event) => setStrategy(event.target.value as typeof strategy)} disabled={busy}><option value="momentum">Momentum</option><option value="mean_reversion">Mean reversion</option></select></label>
          <label>Order notional cap (USD)<input aria-label="Automation order notional cap" type="number" min={10} max={10000} step={10} value={maxOrderNotional} onChange={(event) => setMaxOrderNotional(Number(event.target.value))} disabled={busy} /></label>
          <label>Max trades / UTC day<input aria-label="Automation daily trade limit" type="number" min={1} max={20} value={maxTradesPerDay} onChange={(event) => setMaxTradesPerDay(Number(event.target.value))} disabled={busy} /></label>
          <label>Cycle interval (seconds)<input aria-label="Automation cycle interval" type="number" min={30} max={3600} step={30} value={intervalSeconds} onChange={(event) => setIntervalSeconds(Number(event.target.value))} disabled={busy} /></label>
        </div>
        <fieldset className="automation-symbols"><legend>Fixture symbols</legend>{symbolOptions.map((symbol) => <label key={symbol}><input type="checkbox" checked={symbols.includes(symbol)} onChange={() => setSymbols((items) => items.includes(symbol) ? items.filter((item) => item !== symbol) : [...items, symbol])} disabled={busy} />{symbol}</label>)}</fieldset>
        <div className="automation-actions">
          {!policy?.enabled ? <button className="button button--primary" disabled={busy || !policy || symbols.length === 0} onClick={() => save(true)}><Play size={13} />Enable automation</button> : <button className="button button--secondary" disabled={busy || symbols.length === 0} onClick={() => save(true)}><Check size={13} />Save automation policy</button>}
          <button className="button button--secondary" disabled={busy || !policy?.enabled} onClick={runNow}><Play size={13} />Run paper cycle now</button>
          {policy?.enabled && <button className="button button--danger" disabled={busy} onClick={stop}><Square size={12} />Stop automation</button>}
        </div>
        <p className="automation-disclosure"><ShieldCheck size={13} />Enabling permits autonomous fills only in this workspace’s simulated ledger. Existing position, cash, daily-loss, and emergency-halt rules still apply. This is not investment advice or a broker demo.</p>
      </div>
      <div className="automation-history">
        <div className="automation-history-title"><span><Clock3 size={14} />Persistent decision ledger</span><small>{runs.length} cycle{runs.length === 1 ? '' : 's'}</small></div>
        {latest ? <div className="automation-latest"><div><strong className="mono">{latest.id}</strong><span className={`order-status order-status--${latest.status}`}>{latest.status}</span></div><small>{latest.trigger} · {latest.strategy} · {new Date(latest.createdAt).toLocaleString()} · external order sent: no</small>{latest.error && <p className="negative">{latest.error}</p>}<div className="automation-decision-list">{latest.decisions.map((decision, index) => <article key={`${decision.symbol}-${index}`}><div><strong>{decision.symbol}</strong><span>{decision.signal.toUpperCase()} · {decision.status.replaceAll('_', ' ')}</span></div><p>{decision.reason}</p>{decision.orderId && <small className="mono">{decision.orderId} · {decision.quantity} @ ${decision.referencePrice?.toFixed(2)}</small>}</article>)}</div></div> : <div className="automation-empty"><Database size={20} /><strong>No automation cycles</strong><p>Enable the policy and run a cycle to record explainable fixture-signal decisions.</p></div>}
      </div>
    </div>
  </section>
}
