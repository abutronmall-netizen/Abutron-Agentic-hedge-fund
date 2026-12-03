import { Activity, Beaker, ChevronDown, FlaskConical, LayoutDashboard, LineChart, LockKeyhole, Network, Settings, ShieldCheck, WalletCards, X } from 'lucide-react'
import { Brand } from './Brand'
import type { Page } from '../types'

const navItems: { page: Page; label: string; icon: typeof LayoutDashboard; badge?: string }[] = [
  { page: 'overview', label: 'Overview', icon: LayoutDashboard },
  { page: 'research', label: 'Research desk', icon: Network },
  { page: 'portfolio', label: 'Portfolio', icon: WalletCards },
  { page: 'experiments', label: 'Experiments', icon: FlaskConical, badge: '24' },
  { page: 'strategies', label: 'Strategies', icon: Beaker },
  { page: 'backtests', label: 'Backtests', icon: LineChart },
  { page: 'risk', label: 'Risk guard', icon: ShieldCheck },
]

export function Sidebar({ page, workspace = 'Alpha Lab', actor = 'Local reviewer', role = 'Researcher', onNavigate, open, onClose, onSettings }: { page: Page; workspace?: string; actor?: string; role?: string; onNavigate: (page: Page) => void; open: boolean; onClose: () => void; onSettings: () => void }) {
  return (
    <>
      {open && <button className="sidebar-scrim" onClick={onClose} aria-label="Close navigation" />}
      <aside className={`sidebar ${open ? 'sidebar--open' : ''}`}>
        <div className="sidebar__brand"><Brand /><button className="icon-btn sidebar__close" onClick={onClose} aria-label="Close navigation"><X size={18} /></button></div>
        <button className="workspace-switch" onClick={onSettings} aria-label="Workspace settings">
          <span className="workspace-switch__icon">{workspace.slice(0, 2).toUpperCase()}</span>
          <span><strong>{workspace}</strong><small>Research workspace</small></span>
          <ChevronDown size={14} />
        </button>
        <nav className="sidebar__nav" aria-label="Main navigation">
          <span className="sidebar__label">WORKSPACE</span>
          {navItems.map((item) => {
            const Icon = item.icon
            return <button key={item.page} className={`nav-item ${page === item.page ? 'nav-item--active' : ''}`} onClick={() => onNavigate(item.page)}><Icon size={17} strokeWidth={1.8} /><span>{item.label}</span>{item.badge && <em>{item.badge}</em>}</button>
          })}
          <span className="sidebar__label sidebar__label--second">SYSTEM</span>
          <button className={`nav-item ${page === 'activity' ? 'nav-item--active' : ''}`} onClick={() => onNavigate('activity')}><Activity size={17} strokeWidth={1.8} /><span>Agent activity</span><i className="nav-live-dot" /></button>
          <button className="nav-item" onClick={onSettings}><Settings size={17} strokeWidth={1.8} /><span>Settings</span></button>
        </nav>
        <div className="sidebar__bottom">
          <div className="trading-lock">
            <div className="trading-lock__top"><span><LockKeyhole size={14} /> TRADING LOCKED</span><i /></div>
            <p>Research and demo only.<br />No brokerage connected.</p>
          </div>
          <div className="sidebar-user">
            <div className="avatar">{actor.slice(0, 2).toUpperCase()}</div>
            <div><strong>{actor}</strong><span>{role}</span></div>
            <ChevronDown size={14} />
          </div>
        </div>
      </aside>
    </>
  )
}
