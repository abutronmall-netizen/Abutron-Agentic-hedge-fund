import { useState } from 'react'
import { ArrowRight, Check, LockKeyhole, ShieldCheck, ShoppingCart } from 'lucide-react'
import { api, type ApiPaperOrder } from '../api'
import { Modal } from './Modal'

export function PaperOrderModal({ symbols, initialSymbol, onClose, onCreated }: { symbols: string[]; initialSymbol: string; onClose: () => void; onCreated: (order: ApiPaperOrder) => void }) {
  const [symbol, setSymbol] = useState(initialSymbol)
  const [side, setSide] = useState<'buy' | 'sell'>('buy')
  const [quantity, setQuantity] = useState(1)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [order, setOrder] = useState<ApiPaperOrder | null>(null)

  const submit = async () => {
    setSubmitting(true)
    setError('')
    try {
      const created = await api.createPaperOrder(symbol, side, quantity)
      setOrder(created)
      onCreated(created)
    } catch (reason) { setError((reason as Error).message) }
    finally { setSubmitting(false) }
  }

  return <Modal onClose={onClose} label="Sandbox paper order" className="paper-order-modal" closeDisabled={submitting}>
    <div className="modal-symbol"><ShoppingCart size={23} /></div><span className="modal-eyebrow">SANDBOX-ONLY · HUMAN APPROVAL REQUIRED</span><h2>{order ? 'Order intent recorded.' : 'Create a paper order intent.'}</h2>
    <p className="modal-intro">This ticket cannot reach a broker or live market. Policy checks run first; a separate human decision is required before an internal demo fill.</p>
    {!order ? <>
      <div className="backtest-form"><label>Symbol<div className="select-wrap"><select value={symbol} onChange={(event) => setSymbol(event.target.value)}>{symbols.map((item) => <option key={item}>{item}</option>)}</select></div></label><label>Side<div className="select-wrap"><select value={side} onChange={(event) => setSide(event.target.value as 'buy' | 'sell')}><option value="buy">Buy</option><option value="sell">Sell</option></select></div></label><label>Quantity<input aria-label="Order quantity" type="number" min="0.000001" max="1000000" step="1" value={quantity} onChange={(event) => setQuantity(Number(event.target.value))} /></label></div>
      <div className="dataset-strip"><LockKeyhole size={15} /><div><strong>Internal paper ledger</strong><span>Reference-price fill after approval · no external route</span></div><span>SIMULATED</span></div>
      <div className="modal-note"><ShieldCheck size={15} /><span>Single-name orders that would exceed 5% of NAV are rejected before approval.</span></div>
      {error && <div className="inline-error" role="alert">{error}</div>}
      <div className="modal-footer"><span>Nothing is executed on submission</span><button className="button button--primary" disabled={submitting || !Number.isFinite(quantity) || quantity <= 0} onClick={submit}>{submitting ? 'Checking policy…' : 'Submit for approval'}<ArrowRight size={14} /></button></div>
    </> : <>
      <div className={`order-receipt order-receipt--${order.status}`}><span>{order.status === 'rejected' ? 'POLICY REJECTED' : 'PENDING HUMAN APPROVAL'}</span><strong>{order.side.toUpperCase()} {order.quantity} {order.symbol}</strong><p>{order.reason}</p><small>{order.id} · Reference ${order.referencePrice.toFixed(2)} · Demo only</small></div>
      <div className="modal-footer"><span>No broker order was created</span><button className="button button--primary" onClick={onClose}>Return to review queue<Check size={14} /></button></div>
    </>}
  </Modal>
}
