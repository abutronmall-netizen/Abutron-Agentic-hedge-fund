import { useState } from 'react'
import { ArrowRight, Check, CheckCircle2, ChevronDown, Database, FlaskConical, Play, ShieldCheck, XCircle } from 'lucide-react'
import { Modal } from './Modal'
import { runBacktest } from '../research'
import type { BacktestConfig, BacktestResult } from '../types'
import { api } from '../api'
import { PerformanceChart } from './PerformanceChart'

export function BacktestModal({ onClose, onSave }: { onClose: () => void; onSave: (result: BacktestResult) => void }) {
  const [config, setConfig] = useState<BacktestConfig>({ name: 'Momentum Scout', family: 'Momentum', lookback: 20, threshold: 1, feeBps: 5, seed: 42 })
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<BacktestResult | null>(null)
  const [engine, setEngine] = useState<'server' | 'local'>('server')
  const [notice, setNotice] = useState('')
  const set = <K extends keyof BacktestConfig>(key: K, value: BacktestConfig[K]) => setConfig((current) => ({ ...current, [key]: value }))
  const execute = async () => {
    setRunning(true)
    setNotice('')
    try {
      const persisted = await api.runBacktest(config)
      setResult(persisted)
      setEngine('server')
      setNotice(`Persisted as ${persisted.id} in the backend research ledger.`)
    } catch (error) {
      setResult(runBacktest(config))
      setEngine('local')
      setNotice(`Backend unavailable: ${(error as Error).message}. This result is local-only and uses the browser engine.`)
    } finally { setRunning(false) }
  }
  return <Modal onClose={onClose} label="New backtest" className={`backtest-modal ${result ? 'backtest-modal--results' : ''}`} closeDisabled={running}>
    {!result ? <><div className="modal-symbol"><FlaskConical size={23} /></div><span className="modal-eyebrow">RESEARCH WORKBENCH</span><h2>Run an honest backtest</h2><p className="modal-intro">Define the idea and parameters. The engine handles chronological splits, costs, and risk checks.</p>
      <div className="backtest-form"><label>Experiment name<input value={config.name} onChange={(event) => set('name', event.target.value)} maxLength={40} /></label><label>Strategy family<div className="select-wrap"><select value={config.family} onChange={(event) => set('family', event.target.value as BacktestConfig['family'])}><option>Momentum</option><option>Mean reversion</option><option>Breakout</option></select><ChevronDown size={14} /></div></label><div className="config-row"><label>Lookback window<div className="input-suffix"><input type="number" min="5" max="120" value={config.lookback} onChange={(event) => set('lookback', Math.max(5, Math.min(120, Number(event.target.value))))} /><span>sessions</span></div></label><label>Signal threshold<div className="input-suffix"><input type="number" min="0" max="20" step="0.5" value={config.threshold} onChange={(event) => set('threshold', Number(event.target.value))} /><span>{config.family === 'Mean reversion' ? 'z × 10' : '%'}</span></div></label></div><div className="config-row"><label>Transaction costs<div className="input-suffix"><input type="number" min="0" max="100" value={config.feeBps} onChange={(event) => set('feeBps', Math.max(0, Number(event.target.value)))} /><span>bps</span></div></label><label>Random seed<input type="number" value={config.seed} onChange={(event) => set('seed', Number(event.target.value))} /></label></div></div>
      <div className="dataset-strip"><Database size={15} /><div><strong>Synthetic US equity research set</strong><span>504 sessions · 60 / 20 / 20 chronological split</span></div><span>SIMULATED</span></div>
      <div className="modal-note"><ShieldCheck size={15} /><span>Signals are lagged one session. The engine never optimizes on the holdout; repeated manual tuning would still contaminate it.</span></div>
      <div className="modal-footer"><span>Persistent API first · explicit local fallback</span><button className="button button--primary" disabled={!config.name.trim() || running} onClick={execute}>{running ? <><span className="button-spinner" />Running engine…</> : <><Play size={14} fill="currentColor" />Run backtest</>}</button></div>
    </> : <div className="backtest-results"><div className="results-heading"><span className={`result-seal ${result.passed ? '' : 'result-seal--failed'}`}>{result.passed ? <CheckCircle2 size={25} /> : <XCircle size={25} />}</span><div><span className="modal-eyebrow">BACKTEST COMPLETE</span><h2>{result.passed ? 'Candidate cleared the gates.' : 'Candidate did not make the cut.'}</h2><p>{result.config.name} · {result.config.family} · Seed {result.config.seed}</p></div></div>
      <div className="result-metrics"><div><span>TRAIN SHARPE</span><strong>{result.train.sharpe.toFixed(2)}</strong></div><div><span>VALIDATION</span><strong>{result.validation.sharpe.toFixed(2)}</strong></div><div className="highlight"><span>UNSEEN TEST</span><strong>{result.test.sharpe.toFixed(2)}</strong></div><div><span>TEST RETURN</span><strong className={result.test.annualReturn >= 0 ? 'positive' : 'negative'}>{result.test.annualReturn > 0 ? '+' : ''}{result.test.annualReturn.toFixed(1)}%</strong></div><div><span>MAX DD</span><strong>{result.test.maxDrawdown.toFixed(1)}%</strong></div></div>
      <div className="results-chart"><PerformanceChart data={result.equity} height={210} /><div className="phase-legend"><span><i className="phase-dot phase-dot--train" />TRAIN</span><span><i className="phase-dot phase-dot--validation" />VALIDATION</span><span><i className="phase-dot phase-dot--test" />UNSEEN TEST</span></div></div>
      <div className="result-checks">{result.checks.map((check) => <div key={check.label} className={check.passed ? '' : 'failed'}>{check.passed ? <Check size={13} /> : <XCircle size={13} />}<span>{check.label}</span><strong>{check.value}</strong></div>)}</div>
      <div className={`persistence-note persistence-note--${engine}`}><Database size={13} />{notice}</div>
      <div className="modal-footer"><button className="button button--secondary" onClick={() => setResult(null)}>Adjust parameters</button><button className="button button--primary" onClick={() => onSave(result)}>{engine === 'server' ? 'Open persisted result' : 'Add to local ledger'}<ArrowRight size={14} /></button></div>
    </div>}
  </Modal>
}
