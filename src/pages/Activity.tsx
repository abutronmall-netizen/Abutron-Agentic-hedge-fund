import { useEffect, useMemo, useState } from 'react'
import { Check, CheckCircle2, ChevronDown, CloudUpload, Download, Info, ShieldCheck, Sparkles, WifiOff, XCircle } from 'lucide-react'
import type { ActivityItem } from '../types'
import { api, type ApiAuditEvent } from '../api'

function eventType(event: ApiAuditEvent): ActivityItem['type'] {
  if (/failed|rejected/.test(event.eventType)) return 'reject'
  if (/risk|paper.order/.test(event.eventType)) return 'risk'
  if (/completed|approved|seeded/.test(event.eventType)) return 'success'
  return 'info'
}

export function Activity({ activity, onToast = () => undefined }: { activity: ActivityItem[]; onToast?: (message: string) => void }) {
  const [filter, setFilter] = useState('all')
  const [serverEvents, setServerEvents] = useState<ApiAuditEvent[] | null>(null)
  const [chainValid, setChainValid] = useState<boolean | null>(null)
  const [error, setError] = useState('')
  const [exportBusy, setExportBusy] = useState(false)

  useEffect(() => {
    let active = true
    api.auditEvents().then(async (events) => {
      if (!active) return
      setServerEvents(events)
      try { setChainValid((await api.verifyAudit()).valid) } catch { if (active) setChainValid(null) }
    }).catch((reason: Error) => { if (active) { setServerEvents(null); setError(`Persistent audit API unavailable: ${reason.message}. Showing illustrative local events only.`) } })
    return () => { active = false }
  }, [])

  const persistentItems = useMemo(() => (serverEvents ?? []).map((event) => ({
    id: event.id + 1_000_000,
    type: eventType(event),
    title: event.eventType.replaceAll('.', ' · '),
    detail: `${event.actor} · ${JSON.stringify(event.payload)} · SHA-256 ${event.eventHash.slice(0, 12)}…`,
    time: new Date(event.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
  })), [serverEvents])
  const combined = [...persistentItems, ...activity]
  const visibleActivity = combined.filter((item) => filter === 'all' || item.type === filter)
  const serverIds = new Set(persistentItems.map((item) => item.id))

  const exportAudit = () => {
    const artifact = { exportedAt: new Date().toISOString(), chainValid, persistentEvents: serverEvents ?? [], illustrativeLocalEvents: activity, liveTrading: false }
    const url = URL.createObjectURL(new Blob([JSON.stringify(artifact, null, 2)], { type: 'application/json' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'abutron-audit-trail.json'
    anchor.click()
    URL.revokeObjectURL(url)
  }

  const exportExternal = async () => {
    setExportBusy(true)
    setError('')
    try {
      const result = await api.exportAudit()
      onToast(`External audit export ${result.id} delivered to ${result.location}`)
    } catch (reason) { setError(`External audit export was not delivered: ${(reason as Error).message}`) } finally { setExportBusy(false) }
  }

  return <div className="page-content"><div className="page-heading"><div><div className="eyebrow"><span /> AUDIT TRAIL</div><h1>Nothing happens in the dark.</h1><p>A timestamped record of agent decisions, risk interventions, and data checks.</p></div><div className="page-heading-actions"><button className="button button--secondary heading-action" disabled={exportBusy || !serverEvents} onClick={() => void exportExternal()}><CloudUpload size={14} />{exportBusy ? 'Exporting…' : 'Export to S3'}</button><button className="button button--secondary heading-action" onClick={exportAudit}><Download size={14} />Export audit log</button></div></div>
    <div className={`backend-notice backend-notice--${serverEvents ? 'online' : 'offline'}`}><span>{serverEvents ? <ShieldCheck size={13} /> : <WifiOff size={13} />}{serverEvents ? `${serverEvents.length} persistent events · ${chainValid === true ? 'hash chain verified' : chainValid === false ? 'chain verification failed' : 'verification requires admin access'}` : 'Offline illustrative event history'}</span><small>Export separates persistent and local events</small></div>
    {error && <div className="inline-error"><Info size={15} />{error}</div>}
    <div className="activity-layout"><section className="card full-activity-card"><div className="ledger-toolbar"><div><div className="card-title">Research & control events</div><p>Newest first · Persistent timestamps normalized to UTC by the API</p></div><div className="activity-filter"><select aria-label="Filter event types" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All event types</option><option value="success">Completions</option><option value="reject">Rejections & failures</option><option value="risk">Risk & paper orders</option><option value="info">System events</option></select><ChevronDown size={13} /></div></div><div className="full-activity-list">{visibleActivity.map((item) => {
      const persistent = serverIds.has(item.id)
      return <div className="full-activity-item" key={item.id}><div className={`full-activity-icon full-activity-icon--${item.type}`}>{item.type === 'success' ? <Check size={16} /> : item.type === 'reject' ? <XCircle size={16} /> : item.type === 'risk' ? <ShieldCheck size={16} /> : <Sparkles size={16} />}</div><div><strong>{item.title}</strong><p>{item.detail}</p><span>{persistent ? 'Actor & event hash persisted' : 'Illustrative local demo event'} <i /> {persistent ? chainValid === true ? 'Chain verified' : 'Verification pending' : 'Not a production audit record'}</span></div><time>{item.time}<small>{persistent ? 'API' : 'DEMO'}</small></time></div>
    })}</div></section>
    <aside className="activity-side"><section className="card audit-summary"><div className="card-title">Audit health</div><div className="audit-score"><strong>{serverEvents ? chainValid === true ? '100' : '—' : 'DEMO'}<small>{serverEvents && chainValid === true ? '%' : ''}</small></strong><span><CheckCircle2 size={14} />{serverEvents ? chainValid === true ? 'Chain integrity verified' : 'Verification unavailable' : 'Illustrative records'}</span></div><div className="audit-stat"><span>Persistent events</span><strong>{serverEvents?.length ?? 0}</strong></div><div className="audit-stat"><span>Local demo events</span><strong>{activity.length}</strong></div><div className="audit-stat"><span>Hash algorithm</span><strong>{serverEvents ? 'SHA-256' : 'N/A'}</strong></div><div className="audit-stat"><span>Live order events</span><strong>0</strong></div></section><section className="integrity-note"><Info size={17} /><div><strong>{serverEvents ? 'Append-only hash-chained history' : 'Demo boundary preserved'}</strong><p>{serverEvents ? 'Each event hash covers its actor, payload, timestamp, and previous event hash. Verification detects modification; database-level immutability still depends on deployment permissions.' : 'Local fixture events are useful for product evaluation but are not represented as immutable production audit evidence.'}</p></div></section></aside></div>
  </div>
}
