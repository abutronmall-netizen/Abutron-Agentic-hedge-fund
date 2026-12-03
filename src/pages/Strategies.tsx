import { useMemo, useState } from 'react'
import { ArrowRight, Beaker, CheckCircle2, ChevronDown, Clock3, Plus, Search, ShieldCheck, XCircle } from 'lucide-react'
import { strategies } from '../data'
import type { Strategy, StrategyStatus } from '../types'

const statusLabel: Record<StrategyStatus, string> = { demo: 'In demo', validating: 'Validating', rejected: 'Rejected', draft: 'Draft' }

export function Strategies({ onStrategy, onNew, onPolicy }: { onStrategy: (strategy: Strategy) => void; onNew: () => void; onPolicy: () => void }) {
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const filtered = useMemo(() => strategies.filter((strategy) => (filter === 'all' || strategy.status === filter) && `${strategy.name} ${strategy.family} ${strategy.code}`.toLowerCase().includes(search.toLowerCase())), [filter, search])
  return <div className="page-content">
    <div className="page-heading"><div><div className="eyebrow"><span /> STRATEGY LIBRARY</div><h1>Built to survive scrutiny.</h1><p>Every strategy carries its hypothesis, validation evidence, and risk envelope.</p></div><button className="button button--primary heading-action" onClick={onNew}><Plus size={15} />New experiment</button></div>
    <div className="library-toolbar"><div className="filter-tabs">{['all', 'demo', 'validating', 'rejected'].map((item) => <button key={item} className={filter === item ? 'active' : ''} onClick={() => setFilter(item)}>{item === 'all' ? 'All strategies' : item === 'demo' ? 'In demo' : item[0].toUpperCase() + item.slice(1)}<span>{item === 'all' ? strategies.length : strategies.filter((strategy) => strategy.status === item).length}</span></button>)}</div><div className="table-search"><Search size={14} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search strategies…" /></div></div>
    <div className="strategy-card-grid">{filtered.map((strategy) => <article className="card library-card" key={strategy.id} onClick={() => onStrategy(strategy)}>
      <div className="library-card__top"><span className="strategy-glyph strategy-glyph--large" style={{ background: `${strategy.color}16`, color: strategy.color }}><Beaker size={21} /></span><span className={`status-badge status-badge--${strategy.status}`}>{strategy.status === 'demo' ? <CheckCircle2 size={11} /> : strategy.status === 'rejected' ? <XCircle size={11} /> : <Clock3 size={11} />}{statusLabel[strategy.status]}</span></div>
      <div className="library-card__code">{strategy.code}<span>{strategy.version}</span></div><h2>{strategy.name}</h2><p>{strategy.description}</p>
      <div className="tag-list">{strategy.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>
      <div className="library-card__metrics"><div><span>OOS SHARPE</span><strong>{strategy.sharpe.toFixed(2)}</strong></div><div><span>RETURN</span><strong className={strategy.annualReturn >= 0 ? 'positive' : 'negative'}>{strategy.annualReturn > 0 ? '+' : ''}{strategy.annualReturn.toFixed(1)}%</strong></div><div><span>MAX DD</span><strong>{strategy.maxDrawdown.toFixed(1)}%</strong></div></div>
      <div className="library-card__footer"><span>{strategy.status === 'demo' ? <ShieldCheck size={13} /> : <Clock3 size={13} />}{strategy.lastRun}</span><button>Review<ArrowRight size={13} /></button></div>
    </article>)}</div>
    {filtered.length === 0 && <div className="empty-state card"><Search size={24} /><strong>No strategies found</strong><p>Adjust your search or filter.</p></div>}
    <div className="library-note"><ShieldCheck size={17} /><p><strong>Promotion is never automatic.</strong> Candidates only enter the demo portfolio after unseen-data validation and all six risk checks.</p><button onClick={onPolicy}>Read validation policy<ChevronDown size={13} /></button></div>
  </div>
}
