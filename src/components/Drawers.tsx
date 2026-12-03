import { ArrowRight, Beaker, Check, CheckCircle2, Clock3, Code2, Copy, Download, FlaskConical, ShieldCheck, ShieldX, X, XCircle } from 'lucide-react'
import type { Experiment, Strategy } from '../types'
import { chartData } from '../data'
import { PerformanceChart } from './PerformanceChart'

function exportJson(filename: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

export function StrategyDrawer({ strategy, onClose, onBacktest, onToast }: { strategy: Strategy; onClose: () => void; onBacktest: () => void; onToast: (message: string) => void }) {
  return <div className="drawer-layer"><button className="drawer-backdrop" onClick={onClose} aria-label="Close strategy details" /><aside className="drawer" role="dialog" aria-modal="true" aria-label={`${strategy.name} details`}>
    <div className="drawer-top"><span className="drawer-kicker">STRATEGY DOSSIER</span><button className="icon-btn" onClick={onClose}><X size={18} /></button></div>
    <div className="drawer-strategy-head"><span className="strategy-glyph strategy-glyph--large" style={{ background: `${strategy.color}16`, color: strategy.color }}><Beaker size={22} /></span><div><span>{strategy.code} · {strategy.version}</span><h2>{strategy.name}</h2></div></div>
    <div className="drawer-badges"><span className={`status-badge status-badge--${strategy.status}`}>{strategy.status === 'demo' ? <CheckCircle2 size={11} /> : strategy.status === 'rejected' ? <XCircle size={11} /> : <Clock3 size={11} />}{strategy.status === 'demo' ? 'In demo portfolio' : strategy.status}</span><span className="family-pill">{strategy.family}</span></div>
    <p className="drawer-description">{strategy.description}</p>
    <div className="hypothesis-box"><span><FlaskConical size={13} />RESEARCH HYPOTHESIS</span><p>“{strategy.hypothesis}”</p></div>
    <div className="drawer-metrics"><div><span>OOS SHARPE</span><strong>{strategy.sharpe.toFixed(2)}</strong></div><div><span>ANNUAL RETURN</span><strong className="positive">+{strategy.annualReturn.toFixed(1)}%</strong></div><div><span>MAX DRAWDOWN</span><strong>{strategy.maxDrawdown.toFixed(1)}%</strong></div><div><span>WIN RATE</span><strong>{strategy.winRate.toFixed(1)}%</strong></div></div>
    <section className="drawer-section"><div className="drawer-section-head"><div><strong>Holdout performance</strong><span>{strategy.testPeriod}</span></div><span className="tiny-label">NET OF COSTS</span></div><PerformanceChart data={chartData} height={190} compact /></section>
    <section className="drawer-section"><div className="drawer-section-head"><strong>Validation evidence</strong><span className="tiny-label">6 / 6 PASSED</span></div><div className="check-grid">{['Sealed holdout passed', '2× cost stress passed', 'Drawdown within policy', '4 walk-forward windows', 'No look-ahead detected', 'Parameter stability passed'].map((check) => <div key={check}><Check size={12} />{check}</div>)}</div></section>
    <section className="drawer-section run-artifact"><Code2 size={16} /><div><strong>Reproducible run artifact</strong><span>snapshot_7fd2a9 · seed 17041</span></div><button className="icon-btn" onClick={() => { void navigator.clipboard?.writeText('snapshot_7fd2a9:17041'); onToast('Run hash copied to clipboard') }}><Copy size={15} /></button></section>
    <div className="drawer-footer"><button className="button button--secondary" onClick={() => { exportJson(`${strategy.id}-research-report.json`, { ...strategy, data: 'simulated', liveTrading: false }); onToast('Strategy report downloaded') }}><Download size={14} />Export report</button><button className="button button--primary" onClick={onBacktest}>Run backtest<ArrowRight size={14} /></button></div>
  </aside></div>
}

export function ExperimentDrawer({ experiment, onClose }: { experiment: Experiment; onClose: () => void }) {
  const passed = experiment.result === 'promoted'
  return <div className="drawer-layer"><button className="drawer-backdrop" onClick={onClose} aria-label="Close experiment details" /><aside className="drawer drawer--small" role="dialog" aria-modal="true" aria-label={`${experiment.name} experiment`}>
    <div className="drawer-top"><span className="drawer-kicker">EXPERIMENT RECORD</span><button className="icon-btn" onClick={onClose}><X size={18} /></button></div>
    <span className={`experiment-hero-icon experiment-hero-icon--${experiment.result}`}>{passed ? <CheckCircle2 size={26} /> : experiment.result === 'rejected' ? <ShieldX size={26} /> : <Clock3 size={26} />}</span>
    <h2 className="experiment-drawer-title">{experiment.name}</h2><p className="drawer-description">{experiment.id} · {experiment.family} · Cycle #048</p>
    <span className={`result-badge result-badge--${experiment.result}`}>{experiment.result}</span>
    <div className="drawer-metrics"><div><span>OOS SHARPE</span><strong>{experiment.sharpe?.toFixed(2) ?? '—'}</strong></div><div><span>RETURN</span><strong>{experiment.returnPct?.toFixed(1) ?? '—'}%</strong></div><div><span>MAX DRAWDOWN</span><strong>{experiment.drawdown?.toFixed(1) ?? '—'}%</strong></div><div><span>DURATION</span><strong>{experiment.duration}</strong></div></div>
    <div className={`decision-box ${passed ? 'decision-box--passed' : ''}`}><span>AGENT DECISION</span><strong>{passed ? 'Promoted to demo portfolio' : experiment.result === 'rejected' ? 'Rejected by validation policy' : 'Held for further review'}</strong><p>{experiment.reason}. The original hypothesis, parameters, and data snapshot have been preserved.</p></div>
    <section className="drawer-section"><div className="drawer-section-head"><strong>Evaluation trail</strong></div><div className="evaluation-steps">{['Configuration sealed', 'Training window evaluated', 'Validation window evaluated', 'Unseen holdout scored', 'Risk policy applied'].map((step, index) => <div key={step}><span><Check size={11} /></span><div><strong>{step}</strong><small>03 Dec 2026 · {experiment.created}</small></div>{index === 4 && <ShieldCheck size={14} />}</div>)}</div></section>
    <div className="drawer-footer"><button className="button button--secondary" onClick={onClose}>Close record</button><button className="button button--primary" onClick={() => exportJson(`${experiment.id.replace('–', '-')}-artifact.json`, { ...experiment, cycle: '048', data: 'simulated', liveTrading: false })}><Download size={14} />Export artifact</button></div>
  </aside></div>
}
