import { useEffect, useState } from 'react'
import { Bell, Check, ChevronRight, Menu, Play, Search } from 'lucide-react'
import type { Page } from '../types'
import { api, type ApiNotification } from '../api'

const labels: Record<Page, string> = { overview: 'Overview', research: 'Research desk', portfolio: 'Portfolio', experiments: 'Experiments', strategies: 'Strategies', backtests: 'Backtests', risk: 'Risk guard', activity: 'Agent activity' }

export function Topbar({ page, workspace = 'Alpha Lab', onRun, onSearch, onMenu, onActivity, notificationsOpen, onNotifications }: { page: Page; workspace?: string; onRun: () => void; onSearch: () => void; onMenu: () => void; onActivity: () => void; notificationsOpen: boolean; onNotifications: () => void }) {
  const [items, setItems] = useState<ApiNotification[]>([])
  const [error, setError] = useState('')
  const unread = items.filter((item) => !item.readAt).length

  useEffect(() => {
    let active = true
    const load = () => api.notifications().then((records) => { if (active) { setItems(records); setError('') } }).catch((reason: Error) => { if (active) setError(reason.message) })
    load()
    const timer = window.setInterval(load, 30_000)
    return () => { active = false; window.clearInterval(timer) }
  }, [notificationsOpen])

  const markRead = async (item: ApiNotification) => {
    if (item.readAt) return
    try {
      const updated = await api.readNotification(item.id)
      setItems((records) => records.map((record) => record.id === item.id ? updated : record))
    } catch (reason) { setError((reason as Error).message) }
  }

  return <header className="topbar">
    <div className="topbar__crumbs"><button className="icon-btn mobile-menu" onClick={onMenu} aria-label="Open navigation"><Menu size={20} /></button><span>{workspace}</span><ChevronRight size={13} /><strong>{labels[page]}</strong></div>
    <div className="topbar__actions">
      <span className="system-health"><i /> Live trading locked</span>
      <button className="search-trigger" onClick={onSearch}><Search size={15} /><span>Search</span><kbd>⌘ K</kbd></button>
      <div className="notification-wrap">
        <button className="icon-btn notification-button" onClick={onNotifications} aria-label="Notifications"><Bell size={18} />{unread > 0 && <i />}{unread > 0 && <span className="notification-count" aria-hidden="true">{unread > 9 ? '9+' : unread}</span>}</button>
        {notificationsOpen && <div className="notification-popover">
          <div className="popover-head"><strong>Notifications</strong><span>{unread} unread · persistent</span></div>
          {error && <div className="notification-error">Notification API unavailable: {error}</div>}
          {!error && !items.length && <div className="notification-empty">No persistent notifications yet. Completed research and assigned reviews will appear here.</div>}
          {items.map((item) => <button className={`notification-item ${item.readAt ? 'notification-item--read' : ''}`} key={item.id} onClick={() => void markRead(item)}><span className={`notification-icon ${item.eventType.includes('completed') ? 'notification-icon--green' : ''}`}>{item.eventType.includes('completed') ? <Check size={15} /> : <Bell size={15} />}</span><div><strong>{item.title}</strong><p>{item.body}</p><small>{new Date(item.createdAt).toLocaleString()}{item.readAt ? ' · Read' : ' · Click to mark read'}</small></div></button>)}
          <button className="popover-footer" onClick={onActivity}>View all activity <ChevronRight size={13} /></button>
        </div>}
      </div>
      <button className="button button--primary topbar__run" onClick={onRun}><Play size={14} fill="currentColor" />Run research cycle</button>
    </div>
  </header>
}
