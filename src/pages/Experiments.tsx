import { useMemo, useState } from 'react'
import { ArrowRight, Check, Clock3, Download, FlaskConical, Play, Search, ShieldX, X } from 'lucide-react'
import type { Experiment } from '../types'

const resultLabels = { promoted: 'Promoted', rejected: 'Rejected', review: 'Needs review', running: 'Running' }

export function Experiments({ experiments, onRun, onExport, onSelect }: { experiments: Experiment[]; onRun: () => void; onExport: () => void; onSelect: (experiment: Experiment) => void }) {
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const filtered = useMemo(() => experiments.filter((experiment) => (filter === 'all' || experiment.result === filter) && `${experiment.name} ${experiment.id}`.toLowerCase().includes(search.toLowerCase())), [experiments, filter, search])
  return <div className="page-content">
    <div className="page-heading"><div><div className="eyebrow"><span /> RESEARCH LEDGER</div><h1>Every hypothesis. Every outcome.</h1><p>A transparent record of what the agent tested, rejected, and promoted.</p></div><button className="button button--primary heading-action" onClick={onRun}><Play size={14} fill="currentColor" />New research cycle</button></div>
    <div className="experiment-summary">
      <div><span className="summary-icon summary-icon--dark"><FlaskConical size={19} /></span><p>Total experiments<strong>{experiments.length + 15}</strong><small>Cycle #048</small></p></div>
      <div><span className="summary-icon summary-icon--green"><Check size={19} /></span><p>Promoted<strong>3</strong><small>12.5% pass rate</small></p></div>
      <div><span className="summary-icon summary-icon--red"><ShieldX size={19} /></span><p>Rejected<strong>19</strong><small>Evidence over optimism</small></p></div>
      <div><span className="summary-icon summary-icon--sand"><Clock3 size={19} /></span><p>Compute time<strong>1h 46m</strong><small>Local research worker</small></p></div>
    </div>
    <section className="card ledger-card">
      <div className="ledger-toolbar"><div><div className="card-title">Cycle #048 <span className="status-badge status-badge--complete">COMPLETE</span></div><p>03 Dec 2026 · 02:30–04:16 · Sealed data snapshot</p></div><button className="button button--secondary button--small" onClick={onExport}><Download size={14} />Export CSV</button></div>
      <div className="table-controls"><div className="filter-tabs">{['all', 'promoted', 'rejected', 'review'].map((item) => <button key={item} onClick={() => setFilter(item)} className={filter === item ? 'active' : ''}>{item === 'all' ? 'All runs' : item === 'review' ? 'Needs review' : item[0].toUpperCase() + item.slice(1)}<span>{item === 'all' ? experiments.length : experiments.filter((experiment) => experiment.result === item).length}</span></button>)}</div><div className="table-search"><Search size={14} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search experiments…" /></div></div>
      <div className="strategy-table-wrap"><table className="data-table experiments-table"><thead><tr><th>EXPERIMENT</th><th>FAMILY</th><th>TIME</th><th>OOS SHARPE</th><th>RETURN</th><th>MAX DD</th><th>OUTCOME</th><th /></tr></thead><tbody>
        {filtered.map((experiment) => <tr key={experiment.id} onClick={() => onSelect(experiment)}><td><div className="experiment-name"><strong>{experiment.name}</strong><span>{experiment.id} · {experiment.duration}</span></div></td><td><span className="family-pill">{experiment.family}</span></td><td className="mono muted">{experiment.created}</td><td className="mono strong">{experiment.sharpe?.toFixed(2) ?? '—'}</td><td className={`mono ${(experiment.returnPct ?? 0) >= 0 ? 'positive' : 'negative'}`}>{experiment.returnPct !== null ? `${experiment.returnPct > 0 ? '+' : ''}${experiment.returnPct.toFixed(1)}%` : '—'}</td><td className="mono">{experiment.drawdown !== null ? `${experiment.drawdown.toFixed(1)}%` : '—'}</td><td><span className={`result-badge result-badge--${experiment.result}`}>{experiment.result === 'promoted' ? <Check size={11} /> : experiment.result === 'rejected' ? <X size={11} /> : <Clock3 size={11} />}{resultLabels[experiment.result]}</span></td><td><ArrowRight size={14} className="muted" /></td></tr>)}
      </tbody></table>{filtered.length === 0 && <div className="empty-state"><Search size={24} /><strong>No matching experiments</strong><p>Try a different search or outcome filter.</p></div>}</div>
      <div className="table-footer"><span>Showing {filtered.length} of {experiments.length} recorded runs</span><span>Append-only research archive</span></div>
    </section>
  </div>
}
