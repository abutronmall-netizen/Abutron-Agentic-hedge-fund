import { useState } from 'react'
import { Database, Play, ShieldCheck, Sparkles } from 'lucide-react'
import { Modal } from './Modal'

export function ResearchRunModal({ initialTicker, online, dataProvider, agentProvider, onClose, onStart }: {
  initialTicker: string; online: boolean; dataProvider?: string; agentProvider?: string
  onClose: () => void; onStart: (ticker: string, objective: string, asOf?: string) => void
}) {
  const fixtureMode = !online || dataProvider !== 'public'
  const [ticker, setTicker] = useState(['NVDA', 'MSFT', 'AVGO'].includes(initialTicker) ? initialTicker : 'NVDA')
  const [objective, setObjective] = useState('Full company analysis')
  const [asOf, setAsOf] = useState('')
  const supported = ['NVDA', 'MSFT', 'AVGO'].includes(ticker)
  const start = () => onStart(ticker, objective.trim(), asOf ? new Date(`${asOf}:00Z`).toISOString() : undefined)
  return <Modal onClose={onClose} label="New research run" className="research-run-modal"><div className="modal-symbol"><Sparkles size={23} /></div><span className="modal-eyebrow">BOUNDED RESEARCH COMMISSION</span><h2>Commission the committee.</h2><p className="modal-intro">Define a research objective. Six specialists receive the same sealed evidence bundle but independent bounded contexts.</p>
    <div className="backtest-form">
      <label>Research ticker{fixtureMode ? <div className="select-wrap"><select value={ticker} onChange={(event) => setTicker(event.target.value)}>{['NVDA', 'MSFT', 'AVGO'].map((item) => <option key={item}>{item}</option>)}</select></div> : <input value={ticker} maxLength={16} onChange={(event) => setTicker(event.target.value.toUpperCase().replace(/[^A-Z0-9.-]/g, ''))} placeholder="e.g. NVDA" />}</label>
      <label>Research objective<textarea value={objective} maxLength={1000} rows={4} onChange={(event) => setObjective(event.target.value)} placeholder="What should the committee investigate?" /></label>
      {!fixtureMode && <label>Evidence cutoff (UTC, optional)<input aria-label="Evidence cutoff UTC" type="datetime-local" max={new Date().toISOString().slice(0, 16)} value={asOf} onChange={(event) => setAsOf(event.target.value)} /><small className="field-help">Leave blank for latest eligible evidence. Historical mode filters filing and observation dates on currently retrieved data; it cannot reconstruct a vendor’s historical adjustment vintage.</small></label>}
    </div>
    <div className="dataset-strip"><Database size={15} /><div><strong>{online ? `${dataProvider} evidence · ${agentProvider} agents` : 'Offline illustrative fixtures'}</strong><span>{online ? 'Persistent run · source hashes · tool traces' : 'Local simulation only · no API persistence'}</span></div><span>{online ? 'API' : 'DEMO'}</span></div>
    <div className="modal-note"><ShieldCheck size={15} /><span>Retrieved documents are treated as untrusted evidence. No agent has portfolio or order-write tools. Human approval never creates an order.</span></div>
    <div className="modal-footer"><span>{fixtureMode ? 'Fixture coverage: NVDA, MSFT, AVGO' : 'Ticker must resolve through SEC issuer mapping'}</span><button className="button button--primary" disabled={!ticker.trim() || !objective.trim() || (fixtureMode && !supported)} onClick={start}><Play size={13} fill="currentColor" />{online ? 'Start persisted run' : 'Run offline demo'}</button></div>
  </Modal>
}
