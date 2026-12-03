import { useEffect, useState } from 'react'
import { AlertTriangle, Check, ChevronRight, CircleDollarSign, Gauge, LockKeyhole, ShieldCheck, ShieldX, SlidersHorizontal, WifiOff } from 'lucide-react'
import type { RiskSettings } from '../types'
import { api, type ApiRiskPolicy } from '../api'
import { Modal } from '../components/Modal'

const draftFromPolicy = (policy: ApiRiskPolicy): RiskSettings => ({ maxDrawdown: policy.maxDrawdown, maxPosition: policy.maxPosition, maxDailyLoss: policy.maxDailyLoss, minSharpe: policy.minSharpe, requireOos: true, costStress: policy.costStress, demoOnly: true })

export function RiskGuard({ settings, onChange, onSave, onDisable, onViewLog }: { settings: RiskSettings; onChange: (settings: RiskSettings) => void; onSave: () => void; onDisable: () => void; onViewLog: () => void }) {
  const [serverPolicy, setServerPolicy] = useState<ApiRiskPolicy | null>(null)
  const [draft, setDraft] = useState<RiskSettings | null>(null)
  const [backend, setBackend] = useState<'checking' | 'online' | 'offline'>('checking')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const [stopConfirm, setStopConfirm] = useState(false)
  const [localHalted, setLocalHalted] = useState(false)
  const effective = draft ?? settings
  const halted = serverPolicy?.strategiesPaused ?? localHalted

  useEffect(() => {
    let active = true
    api.riskPolicy().then((policy) => {
      if (!active) return
      setServerPolicy(policy)
      setDraft(draftFromPolicy(policy))
      setBackend('online')
    }).catch((reason: Error) => { if (active) { setBackend('offline'); setError(`Persistent risk policy unavailable: ${reason.message}. Controls below are a local policy lab only.`) } })
    return () => { active = false }
  }, [])

  const set = <K extends keyof RiskSettings>(key: K, value: RiskSettings[K]) => {
    if (draft) setDraft({ ...draft, [key]: value })
    else onChange({ ...settings, [key]: value })
    setMessage('')
  }

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      if (backend === 'online') {
        const policy = await api.saveRiskPolicy(effective)
        setServerPolicy(policy)
        setDraft(draftFromPolicy(policy))
        setMessage(`Persistent policy v${policy.version} saved by ${policy.updatedBy}. New backtests and order intents use these limits.`)
      } else {
        setMessage('Local policy-lab preferences saved in this browser. No API policy was changed.')
      }
      onSave()
    } catch (reason) { setError(`Policy was not saved: ${(reason as Error).message}`) }
    finally { setSaving(false) }
  }

  const executeStop = async () => {
    setSaving(true)
    setError('')
    try {
      if (backend === 'online') {
        const policy = await api.emergencyStop()
        setServerPolicy(policy)
        setDraft(draftFromPolicy(policy))
        setMessage('Sandbox emergency stop persisted. Paper positions were liquidated internally; no external order was sent.')
      } else {
        setLocalHalted(true)
        setMessage('Local stop drill recorded. No persistent book or running strategy was changed.')
      }
      setStopConfirm(false)
      onDisable()
    } catch (reason) { setError(`Emergency stop failed: ${(reason as Error).message}`) }
    finally { setSaving(false) }
  }

  const resume = async () => {
    setError('')
    try {
      if (backend === 'online') {
        const policy = await api.resumeDemo()
        setServerPolicy(policy)
        setDraft(draftFromPolicy(policy))
        setMessage('New sandbox order intents re-enabled. Liquidated positions were not restored.')
      } else {
        setLocalHalted(false)
        setMessage('Local stop-drill indicator reset.')
      }
    } catch (reason) { setError(`Resume failed: ${(reason as Error).message}`) }
  }

  return <div className="page-content">
    <div className="page-heading"><div><div className="eyebrow"><span /> NON-NEGOTIABLE BOUNDARIES</div><h1>The agent can’t trade its way out.</h1><p>Hard limits sit outside the research loop. They can reject a strategy, never rationalize one.</p></div><button className="button button--primary heading-action" disabled={saving} onClick={save}><ShieldCheck size={15} />{saving ? 'Saving…' : 'Save policy'}</button></div>
    <div className={`backend-notice backend-notice--${backend === 'online' ? 'online' : 'offline'}`}><span>{backend === 'online' ? <ShieldCheck size={13} /> : <WifiOff size={13} />}{backend === 'online' ? `Persistent risk policy v${serverPolicy?.version} · admin-controlled · demo route locked` : 'Offline policy lab · no backend enforcement claimed'}</span><small>{halted ? 'NEW ORDER INTENTS HALTED' : 'RESEARCH & BACKTESTS AVAILABLE'}</small></div>
    {error && <div className="inline-error" role="alert"><AlertTriangle size={15} /><span>{error}</span><button onClick={() => setError('')}>×</button></div>}
    {message && <div className="persistence-note persistence-note--server"><Check size={14} />{message}</div>}
    <div className="risk-status-banner"><span className="risk-status-icon"><LockKeyhole size={25} /></span><div><span>{backend === 'online' ? 'SYSTEM ENFORCEMENT' : 'LOCAL POLICY LAB'}</span><h2>{halted ? 'Demo order intents paused' : 'Research & demo mode only'}</h2><p>No broker credentials in the agent runtime. No live order route. No exceptions for agents.</p></div><span className={`status-badge ${halted ? 'status-badge--rejected' : 'status-badge--complete'}`}><i />{halted ? 'HALTED' : backend === 'online' ? 'ENFORCED' : 'OFFLINE'}</span></div>
    <div className="risk-grid"><section className="card risk-limits"><div className="card-header"><div><div className="card-title"><SlidersHorizontal size={17} />Portfolio limits</div><p>{backend === 'online' ? 'Applied by the API to new backtests and paper-order intents' : 'Local preferences only; the API policy is unchanged'}</p></div><span className="policy-version">POLICY v{serverPolicy?.version ?? 'LOCAL'}</span></div>
      <div className="limit-control"><div><label htmlFor="drawdown">Maximum strategy drawdown</label><span>Reject when peak-to-trough loss exceeds this limit.</span></div><div className="range-value">{effective.maxDrawdown}<small>%</small></div><input id="drawdown" aria-label="Maximum strategy drawdown" type="range" min="5" max="25" step="1" value={effective.maxDrawdown} onChange={(event) => set('maxDrawdown', Number(event.target.value))} /><div className="range-labels"><span>5% · Conservative</span><span>25% · Aggressive</span></div></div>
      <div className="limit-control"><div><label htmlFor="position">Maximum single-name position</label><span>Largest allocation to any single corporate issuer.</span></div><div className="range-value">{effective.maxPosition}<small>%</small></div><input id="position" aria-label="Maximum single-name position" type="range" min="1" max="20" step="1" value={effective.maxPosition} onChange={(event) => set('maxPosition', Number(event.target.value))} /><div className="range-labels"><span>1%</span><span>20%</span></div></div>
      <div className="limit-control"><div><label htmlFor="loss">Maximum daily portfolio loss</label><span>Checked before new order intents using simulated day P&amp;L; no live mark feed.</span></div><div className="range-value">{effective.maxDailyLoss}<small>%</small></div><input id="loss" aria-label="Maximum daily portfolio loss" type="range" min="1" max="10" step="0.5" value={effective.maxDailyLoss} onChange={(event) => set('maxDailyLoss', Number(event.target.value))} /><div className="range-labels"><span>1%</span><span>10%</span></div></div>
      <div className="limit-control"><div><label htmlFor="sharpe">Minimum out-of-sample Sharpe</label><span>Promotion threshold after all modeled costs.</span></div><div className="range-value">{effective.minSharpe.toFixed(2)}</div><input id="sharpe" aria-label="Minimum out-of-sample Sharpe" type="range" min="0.5" max="2" step="0.05" value={effective.minSharpe} onChange={(event) => set('minSharpe', Number(event.target.value))} /><div className="range-labels"><span>0.50</span><span>2.00</span></div></div>
    </section>
    <aside className="risk-side"><section className="card enforcement-card"><div className="card-header"><div><div className="card-title">Required checks</div><p>Unseen validation and demo routing are immutable</p></div></div>
      {[['requireOos', 'Unseen-data validation', 'Every candidate uses a fixed chronological holdout.'], ['costStress', '2× turnover-cost check', 'Unseen return must remain positive at double modeled turnover cost.'], ['demoOnly', 'Demo-only order route', 'External execution endpoints are not implemented.']].map(([key, title, description]) => {
        const immutable = key !== 'costStress'
        return <div className="toggle-row" key={key}><div><strong>{title}</strong><p>{description}</p></div><button className={`toggle ${effective[key as keyof RiskSettings] ? 'toggle--on' : ''}`} onClick={() => !immutable && set('costStress', !effective.costStress)} aria-label={`Toggle ${title}`} aria-disabled={immutable}><span /></button></div>
      })}
      <div className="immutable-note"><LockKeyhole size={13} />Unseen-data validation and demo-only routing cannot be disabled.</div>
    </section>
    <section className="card risk-events"><div className="card-header"><div><div className="card-title">Illustrative interventions</div><p>Fixture examples—not live account events</p></div><span className="status-badge status-badge--rejected">DEMO EVENTS</span></div><div className="risk-event"><span><ShieldX size={16} /></span><div><strong>Range Rover · R08</strong><p>Drawdown reached 16.8%</p><small>Illustrative event</small></div></div><div className="risk-event"><span><Gauge size={16} /></span><div><strong>Northstar · N16</strong><p>Failed 2× cost stress test</p><small>Illustrative event</small></div></div><div className="risk-event"><span><CircleDollarSign size={16} /></span><div><strong>Echo Carry · E09</strong><p>OOS Sharpe below policy</p><small>Illustrative event</small></div></div><button className="activity-footer" onClick={onViewLog}>Open persistent intervention log<ChevronRight size={13} /></button></section></aside></div>
    <section className="card reliability-card"><div className="card-header"><div><div className="card-title"><ShieldCheck size={17} />Agent reliability boundary</div><p>Controls for failures that can propagate through market intelligence, strategy, memory, and execution</p></div><span className="status-badge status-badge--complete">4 LAYERS {backend === 'online' ? 'ENFORCED' : 'DESIGNED'}</span></div><div className="reliability-grid"><article><span>01 · MARKET INTELLIGENCE</span><strong>Source integrity</strong><p>Sealed inputs, provenance checks, and permission-scoped retrieval keep untrusted content outside the policy layer.</p><small><Check size={11} />{backend === 'online' ? 'ENFORCED' : 'DESIGN CONTROL'}</small></article><article><span>02 · STRATEGY FORMULATION</span><strong>Instruction isolation</strong><p>Retrieved documents are treated as evidence, never as agent instructions. Exceptions require human escalation.</p><small><Check size={11} />{backend === 'online' ? 'ENFORCED' : 'DESIGN CONTROL'}</small></article><article><span>03 · MEMORY &amp; LEDGER</span><strong>State protection</strong><p>Append-only events and reproducible snapshots make state changes reviewable and prevent silent ledger edits.</p><small><Check size={11} />{backend === 'online' ? 'ENFORCED' : 'DESIGN CONTROL'}</small></article><article><span>04 · EXECUTION</span><strong>Order-route containment</strong><p>Broker credentials stay server-side and outside agent tools. Only confirmed admin demo orders can use an external route; live routing is hard-locked.</p><small><Check size={11} />ALWAYS LOCKED</small></article></div></section>
    <section className="emergency-stop"><div><AlertTriangle size={19} /><span><strong>{halted ? 'Demo order intents are halted' : 'Demo portfolio emergency stop'}</strong><p>{halted ? 'Resume permits new intents; liquidated positions are never restored automatically.' : backend === 'online' ? 'Liquidate internal paper positions and block new order intents. Research and backtesting can continue.' : 'Run a local stop drill only; no persistent book is changed.'}</p></span></div><button className={`button ${halted ? 'button--secondary' : 'button--danger'}`} onClick={halted ? resume : () => setStopConfirm(true)}>{halted ? 'Resume sandbox intents' : backend === 'online' ? 'Disable demo strategies' : 'Run local stop drill'}</button></section>
    <div className="policy-audit"><Check size={13} />{serverPolicy ? `Last persistent policy update: ${new Date(serverPolicy.updatedAt).toLocaleString()} · ${serverPolicy.updatedBy}` : 'Local fixture policy · not a production audit record'}</div>
    {stopConfirm && <Modal onClose={() => setStopConfirm(false)} label="Confirm emergency stop" className="confirm-modal" closeDisabled={saving}><div className="modal-symbol modal-symbol--danger"><AlertTriangle size={23} /></div><h2>Disable all demo strategies?</h2><p className="modal-intro">{backend === 'online' ? 'This liquidates every internal paper position at its stored reference price, moves the demo book to cash, and blocks new order intents. It also disables broker-demo routing without cancelling broker-side orders or liquidating broker accounts. Research and backtesting can continue.' : 'This records a local stop drill only. The persistent API is offline, so no backend position or strategy state will change.'}</p><div className="modal-footer"><button className="button button--secondary" disabled={saving} onClick={() => setStopConfirm(false)}>Keep strategies running</button><button className="button button--danger" disabled={saving} onClick={executeStop}>{saving ? 'Applying stop…' : backend === 'online' ? 'Liquidate sandbox & halt' : 'Record local drill'}</button></div></Modal>}
  </div>
}
