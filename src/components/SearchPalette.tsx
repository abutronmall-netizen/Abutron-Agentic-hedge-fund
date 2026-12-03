import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Beaker, FileText, FlaskConical, LayoutDashboard, Network, Search, ShieldCheck, WalletCards } from 'lucide-react'
import { strategies } from '../data'
import type { Page, Strategy } from '../types'

const pages: { id: Page; label: string; description: string; icon: typeof LayoutDashboard }[] = [
  { id: 'overview', label: 'Overview', description: 'Research summary and overnight cycle', icon: LayoutDashboard },
  { id: 'research', label: 'Research desk', description: 'Multi-agent investment committee and cited briefs', icon: Network },
  { id: 'portfolio', label: 'Portfolio', description: 'Paper positions, exposures, and scenarios', icon: WalletCards },
  { id: 'experiments', label: 'Experiments', description: 'Hypothesis ledger and outcomes', icon: FlaskConical },
  { id: 'backtests', label: 'Backtests', description: 'Validation workspace and artifacts', icon: FileText },
  { id: 'risk', label: 'Risk guard', description: 'Limits, checks, and interventions', icon: ShieldCheck },
]

export function SearchPalette({ onClose, onNavigate, onStrategy }: { onClose: () => void; onNavigate: (page: Page) => void; onStrategy: (strategy: Strategy) => void }) {
  const [query, setQuery] = useState('')
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => { input.current?.focus() }, [])
  const matchingPages = useMemo(() => pages.filter((page) => `${page.label} ${page.description}`.toLowerCase().includes(query.toLowerCase())), [query])
  const matchingStrategies = useMemo(() => strategies.filter((strategy) => `${strategy.name} ${strategy.code} ${strategy.family}`.toLowerCase().includes(query.toLowerCase())), [query])
  return <div className="modal-layer search-layer"><button className="modal-backdrop" onClick={onClose} aria-label="Close search" /><section className="command-palette" role="dialog" aria-modal="true" aria-label="Search workspace"><div className="command-input"><Search size={19} /><input ref={input} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search strategies, runs, or pages…" onKeyDown={(event) => { if (event.key === 'Escape') onClose() }} /><kbd>ESC</kbd></div><div className="command-results">
    {matchingPages.length > 0 && <div className="command-group"><span className="command-label">PAGES</span>{matchingPages.map((page) => { const Icon = page.icon; return <button key={page.id} onClick={() => onNavigate(page.id)}><span className="command-result-icon"><Icon size={17} /></span><div><strong>{page.label}</strong><small>{page.description}</small></div><ArrowRight size={14} /></button> })}</div>}
    {matchingStrategies.length > 0 && <div className="command-group"><span className="command-label">STRATEGIES</span>{matchingStrategies.slice(0, query ? 5 : 3).map((strategy) => <button key={strategy.id} onClick={() => onStrategy(strategy)}><span className="command-result-icon"><Beaker size={17} /></span><div><strong>{strategy.name}</strong><small>{strategy.code} · {strategy.family}</small></div><span className={`status-dot status-dot--${strategy.status}`} /></button>)}</div>}
    {matchingPages.length === 0 && matchingStrategies.length === 0 && <div className="empty-state"><Search size={24} /><strong>No results for “{query}”</strong><p>Try a strategy name, run ID, or page.</p></div>}
  </div><div className="command-footer"><span><kbd>↑</kbd><kbd>↓</kbd> to navigate</span><span><kbd>↵</kbd> to open</span><span>Searches this workspace only</span></div></section></div>
}
