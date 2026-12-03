import { useEffect, useState } from 'react'
import { Bell, Check, Clock3, Database, KeyRound, Settings2 } from 'lucide-react'
import { api, type ApiSystemConfig } from '../api'
import { Modal } from './Modal'

export function SettingsModal({ onClose, onSave }: { onClose: () => void; onSave: () => void }) {
  const [schedule, setSchedule] = useState(() => localStorage.getItem('abutron-reminder') !== 'false')
  const [notifications, setNotifications] = useState(() => localStorage.getItem('abutron-notifications') !== 'false')
  const [time, setTime] = useState(() => localStorage.getItem('abutron-reminder-time') || '02:30')
  const [apiKey, setApiKey] = useState(() => sessionStorage.getItem('abutron-api-key') || '')
  const [config, setConfig] = useState<ApiSystemConfig | null>(null)
  const [actor, setActor] = useState('Checking API identity…')
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([api.config(), api.session()]).then(([systemConfig, session]) => {
      setConfig(systemConfig)
      setActor(`${session.actor} · ${session.role}`)
    }).catch((reason: Error) => { setError(reason.message); setActor('Offline fixture reviewer') })
  }, [])

  const save = () => {
    localStorage.setItem('abutron-reminder', String(schedule))
    localStorage.setItem('abutron-reminder-time', time)
    localStorage.setItem('abutron-notifications', String(notifications))
    if (apiKey.trim()) sessionStorage.setItem('abutron-api-key', apiKey.trim())
    else sessionStorage.removeItem('abutron-api-key')
    onSave()
  }

  return <Modal onClose={onClose} label="Workspace settings" className="settings-modal"><div className="modal-symbol"><Settings2 size={23} /></div><span className="modal-eyebrow">ALPHA LAB</span><h2>Workspace settings</h2><p className="modal-intro">Review server capabilities, configure API access for this browser session, and save local interface preferences.</p>
    <div className="settings-section"><div className="settings-section-title"><Database size={16} /><strong>Research environment</strong></div><div className="environment-row"><span>API identity</span><strong>{actor}</strong></div><div className="environment-row"><span>Data provider</span><strong>{config?.dataProvider ?? 'Unavailable · fixture fallback'}</strong></div><div className="environment-row"><span>Agent provider</span><strong>{config ? `${config.agentProvider} · ${config.model}` : 'Local deterministic demo'}</strong></div><div className="environment-row"><span>Execution route</span><strong className="locked-value">Sandbox only · live locked</strong></div>{error && <p className="settings-error">{error}. No API setting has been applied yet.</p>}</div>
    <div className="settings-section"><div className="settings-section-title"><KeyRound size={16} /><strong>API access</strong></div><label>Session API key<input type="password" autoComplete="off" value={apiKey} onChange={(event) => setApiKey(event.target.value)} placeholder="Required only when server keys are enabled" /></label><p className="settings-help">Stored in sessionStorage for this tab only. Use an admin key to approve sandbox orders or verify the audit chain. Never embed production secrets in the frontend build.</p></div>
    <div className="settings-section"><div className="settings-section-title"><Clock3 size={16} /><strong>Research schedule</strong></div><div className="environment-row"><span>Server scheduler</span><strong>{config?.scheduler.enabled ? `Enabled · ${config.scheduler.timeUtc} UTC` : 'Disabled by server configuration'}</strong></div><div className="environment-row"><span>Scheduled coverage</span><strong>{config?.scheduler.tickers.join(', ') || '—'}</strong></div><p className="settings-help">The authoritative schedule is controlled by server environment variables so browser changes cannot dispatch agents.</p><div className="toggle-row"><div><strong>Local schedule reminder</strong><p>Display preference only; this does not start a research run.</p></div><button aria-label="Toggle local schedule reminder" className={`toggle ${schedule ? 'toggle--on' : ''}`} onClick={() => setSchedule(!schedule)}><span /></button></div><label className={!schedule ? 'disabled-label' : ''}>Reminder time (UTC)<input type="time" value={time} onChange={(event) => setTime(event.target.value)} disabled={!schedule} /></label></div>
    <div className="settings-section"><div className="settings-section-title"><Bell size={16} /><strong>Notifications</strong></div><div className="toggle-row"><div><strong>Local completion-summary preference</strong><p>Saved in this browser; server notification delivery is not configured.</p></div><button aria-label="Toggle notification preference" className={`toggle ${notifications ? 'toggle--on' : ''}`} onClick={() => setNotifications(!notifications)}><span /></button></div></div>
    <div className="modal-footer"><span>Local preferences apply on save; reload runs to use a new API key</span><button className="button button--primary" onClick={save}><Check size={14} />Save settings</button></div>
  </Modal>
}
