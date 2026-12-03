import { Bell, Check, ChevronRight, Menu, Play, Search } from 'lucide-react'
import type { Page } from '../types'

const labels: Record<Page, string> = { overview: 'Overview', research: 'Research desk', portfolio: 'Portfolio', experiments: 'Experiments', strategies: 'Strategies', backtests: 'Backtests', risk: 'Risk guard', activity: 'Agent activity' }

export function Topbar({ page, onRun, onSearch, onMenu, onActivity, notificationsOpen, onNotifications }: { page: Page; onRun: () => void; onSearch: () => void; onMenu: () => void; onActivity: () => void; notificationsOpen: boolean; onNotifications: () => void }) {
  return (
    <header className="topbar">
      <div className="topbar__crumbs"><button className="icon-btn mobile-menu" onClick={onMenu} aria-label="Open navigation"><Menu size={20} /></button><span>Alpha Lab</span><ChevronRight size={13} /><strong>{labels[page]}</strong></div>
      <div className="topbar__actions">
        <span className="system-health"><i /> Live trading locked</span>
        <button className="search-trigger" onClick={onSearch}><Search size={15} /><span>Search</span><kbd>⌘ K</kbd></button>
        <div className="notification-wrap">
          <button className="icon-btn notification-button" onClick={onNotifications} aria-label="Notifications"><Bell size={18} /><i /></button>
          {notificationsOpen && <div className="notification-popover">
            <div className="popover-head"><strong>Notifications</strong><span>2 illustrative events</span></div>
            <div className="notification-item"><span className="notification-icon notification-icon--green"><Check size={15} /></span><div><strong>Cycle #048 complete</strong><p>3 strategies promoted to demo.</p><small>18 minutes ago</small></div></div>
            <div className="notification-item"><span className="notification-icon"><Bell size={15} /></span><div><strong>Risk guard blocked 2 runs</strong><p>Review drawdown threshold events.</p><small>42 minutes ago</small></div></div>
            <button className="popover-footer" onClick={onActivity}>View all activity <ChevronRight size={13} /></button>
          </div>}
        </div>
        <button className="button button--primary topbar__run" onClick={onRun}><Play size={14} fill="currentColor" />Run research cycle</button>
      </div>
    </header>
  )
}
