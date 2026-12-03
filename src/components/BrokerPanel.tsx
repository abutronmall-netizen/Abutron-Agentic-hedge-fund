import { FormEvent, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Cable, Check, CheckCircle2, CircleStop, KeyRound, LockKeyhole, Plus, RefreshCw, Send, Server, ShieldCheck, Unplug } from 'lucide-react'
import { api, createBrokerClientOrderId as clientOrderId, type ApiBrokerAccount, type ApiBrokerAccountInput, type ApiBrokerCapabilities, type ApiBrokerOrder } from '../api'
import '../broker.css'

const emptyAccount: ApiBrokerAccountInput = {
  alias: '', broker: 'fp_markets', platform: 'mt5', environment: 'demo', server: '', credentialSecretRef: 'ABUTRON_BROKER_DEMO', symbolMap: {}, maxOrderVolumeLots: 0.1, maxOrderNotional: 250, maxDailyOrders: 2,
}
const confirmationPhrase = 'SEND DEMO ORDER'

export function BrokerPanel({ onToast }: { onToast: (message: string) => void }) {
  const [accounts, setAccounts] = useState<ApiBrokerAccount[]>([])
  const [orders, setOrders] = useState<ApiBrokerOrder[]>([])
  const [capabilities, setCapabilities] = useState<ApiBrokerCapabilities | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [showSetup, setShowSetup] = useState(false)
  const [accountForm, setAccountForm] = useState<ApiBrokerAccountInput>(emptyAccount)
  const [symbols, setSymbols] = useState('EURUSD:EURUSD')
  const [selectedAccount, setSelectedAccount] = useState('')
  const [symbol, setSymbol] = useState('EURUSD')
  const [side, setSide] = useState<'buy' | 'sell'>('buy')
  const [volume, setVolume] = useState('0.01')
  const [intentId, setIntentId] = useState(clientOrderId)
  const [validated, setValidated] = useState<ApiBrokerOrder | null>(null)
  const [confirmation, setConfirmation] = useState('')

  const demoAccounts = useMemo(() => accounts.filter((account) => account.environment === 'demo'), [accounts])
  const account = demoAccounts.find((item) => item.id === selectedAccount)

  const refresh = async () => {
    const [nextAccounts, nextOrders, nextCapabilities] = await Promise.all([api.brokerAccounts(), api.brokerOrders(), api.brokerCapabilities()])
    setAccounts(nextAccounts)
    setOrders(nextOrders)
    setCapabilities(nextCapabilities)
    setSelectedAccount((current) => nextAccounts.some((item) => item.id === current && item.environment === 'demo') ? current : nextAccounts.find((item) => item.environment === 'demo')?.id ?? '')
  }

  useEffect(() => {
    let active = true
    refresh().catch((reason: Error) => { if (active) setError(`Broker API unavailable: ${reason.message}`) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  const run = async (key: string, action: () => Promise<unknown>, message?: string) => {
    setBusy(key); setError('')
    try {
      await action()
      await refresh()
      if (message) onToast(message)
      return true
    } catch (reason) {
      setError((reason as Error).message)
      try { await refresh() } catch { /* retain the original action error */ }
      return false
    } finally { setBusy('') }
  }

  const createAccount = async (event: FormEvent) => {
    event.preventDefault()
    const symbolMap = Object.fromEntries(symbols.split(',').map((pair) => pair.split(':').map((value) => value.trim())).filter((pair) => pair[0] && pair[1]))
    await run('create-account', async () => {
      const created = await api.createBrokerAccount({ ...accountForm, symbolMap })
      setShowSetup(false)
      setAccountForm(emptyAccount)
      if (created.environment === 'demo') setSelectedAccount(created.id)
    }, 'Broker account alias saved · routing remains disabled')
  }

  const validate = async (event: FormEvent) => {
    event.preventDefault()
    if (!account) return
    setValidated(null); setConfirmation('')
    const succeeded = await run('validate', async () => {
      const result = await api.validateBrokerOrder(account.id, { clientOrderId: intentId, symbol, side, volumeLots: Number(volume) })
      if (result.status !== 'validated') throw new Error(result.error || `Order ${result.status}; no external order was sent`)
      setValidated(result)
    })
    if (!succeeded) setIntentId(clientOrderId())
  }

  const submit = async () => {
    if (!validated || confirmation !== confirmationPhrase) return
    await run('submit', async () => {
      const result = await api.submitBrokerOrder(validated.id, confirmation)
      setValidated(null); setConfirmation(''); setIntentId(clientOrderId())
      onToast(`Broker demo ${result.clientOrderId}: ${result.status.replaceAll('_', ' ')}`)
      if (result.status === 'unknown') setError('Outcome unknown. Reconcile by client order ID before taking any further action; never retry blindly.')
    })
  }

  return <section className="card broker-panel" aria-labelledby="broker-panel-title">
    <div className="card-header"><div><div className="card-title" id="broker-panel-title"><Cable size={16} />Broker connectivity</div><p>MT5 and cTrader · Explicit broker-demo orders · Separate from the internal paper ledger</p></div><div className="broker-header-actions"><span className="status-badge status-badge--pending"><LockKeyhole size={11} />LIVE HARD-LOCKED</span><button className="button button--secondary" onClick={() => setShowSetup((value) => !value)}><Plus size={13} />Account alias</button></div></div>

    <div className="broker-lock-banner"><ShieldCheck size={18} /><div><strong>Demo path available only after real account validation. Real-money routing is disabled in code.</strong><p>Server opt-in, fresh connection, account routing, order limits and an admin confirmation are all required. Accepted is not filled. Emergency stop disables future routing; it does not cancel broker-side orders.</p></div><button className="button button--danger" disabled={busy === 'emergency'} onClick={() => run('emergency', () => api.emergencyStop(), 'Emergency stop applied · broker routing disabled')}><CircleStop size={14} />Emergency stop</button></div>
    {error && <div className="inline-error" role="alert"><AlertTriangle size={15} /><span>{error}</span><button aria-label="Dismiss broker error" onClick={() => setError('')}>×</button></div>}

    <div className="broker-runtime-grid">
      {(['mt5', 'ctrader'] as const).map((platform) => <article key={platform}><span>{platform === 'mt5' ? 'METATRADER 5' : 'CTRADER OPEN API'}</span><strong>{capabilities?.platforms[platform]?.runtimeReady ? 'Runtime dependency ready' : 'Runtime not connected'}</strong><small>{capabilities?.platforms[platform]?.runtimeRequirement ?? 'Loading runtime capabilities…'}</small><code>{capabilities?.platforms[platform]?.demoHost}</code></article>)}
      <article><span>EXTERNAL DEMO EXECUTION</span><strong className={capabilities?.demoExecutionEnabled ? 'positive' : ''}>{capabilities?.demoExecutionEnabled ? 'Server opt-in enabled' : 'Server opt-in disabled'}</strong><small>No autonomous broker route. Each order requires a persisted intent and explicit admin confirmation.</small><code>BROKER_DEMO_EXECUTION_ENABLED</code></article>
    </div>

    {showSetup && <form className="broker-account-form" onSubmit={createAccount}>
      <div className="broker-section-heading"><div><strong>Configure an account alias</strong><p>Choose any broker/platform pairing. Credentials stay in the broker runtime environment; only the secret-prefix name is stored.</p></div><KeyRound size={17} /></div>
      <div className="broker-form-grid">
        <label>Account alias<input required minLength={2} maxLength={120} value={accountForm.alias} onChange={(event) => setAccountForm({ ...accountForm, alias: event.target.value })} placeholder="FP Markets demo 01" /></label>
        <label>Broker<select value={accountForm.broker} onChange={(event) => setAccountForm({ ...accountForm, broker: event.target.value as ApiBrokerAccountInput['broker'] })}><option value="fp_markets">FP Markets</option><option value="ic_markets">IC Markets</option></select></label>
        <label>Platform<select value={accountForm.platform} onChange={(event) => { const platform = event.target.value as ApiBrokerAccountInput['platform']; setAccountForm({ ...accountForm, platform, server: platform === 'ctrader' ? '' : accountForm.server }) }}><option value="mt5">MetaTrader 5</option><option value="ctrader">cTrader</option></select></label>
        <label>Environment<select value={accountForm.environment} onChange={(event) => setAccountForm({ ...accountForm, environment: event.target.value as ApiBrokerAccountInput['environment'] })}><option value="demo">Broker demo</option><option value="live">Live · read-only checks only</option></select></label>
        <label>Broker server<input maxLength={160} value={accountForm.server} onChange={(event) => setAccountForm({ ...accountForm, server: event.target.value })} placeholder={accountForm.platform === 'mt5' ? 'Exact MT5 account server' : 'Derived from demo/live host'} required={accountForm.platform === 'mt5'} disabled={accountForm.platform === 'ctrader'} /></label>
        <label>Secret prefix<input required minLength={3} maxLength={120} pattern="[A-Z0-9_]+" value={accountForm.credentialSecretRef} onChange={(event) => setAccountForm({ ...accountForm, credentialSecretRef: event.target.value.toUpperCase() })} /></label>
        <label>Symbol map<input value={symbols} onChange={(event) => setSymbols(event.target.value)} placeholder="EURUSD:EURUSD,XAUUSD:GOLD" /></label>
        <label>Max lots / order<input type="number" min="0.000001" max="100" step="0.01" value={accountForm.maxOrderVolumeLots} onChange={(event) => setAccountForm({ ...accountForm, maxOrderVolumeLots: Number(event.target.value) })} /></label>
        <label>Max notional / order<input type="number" min="10" max="100000" step="1" value={accountForm.maxOrderNotional} onChange={(event) => setAccountForm({ ...accountForm, maxOrderNotional: Number(event.target.value) })} /></label>
        <label>Max attempts / day<input type="number" min="1" max="20" value={accountForm.maxDailyOrders} onChange={(event) => setAccountForm({ ...accountForm, maxDailyOrders: Number(event.target.value) })} /></label>
      </div>
      <div className="form-actions"><button type="button" className="button button--secondary" onClick={() => setShowSetup(false)}>Cancel</button><button className="button button--primary" disabled={busy === 'create-account'}>{busy === 'create-account' ? 'Saving…' : 'Save with routing off'}</button></div>
    </form>}

    <div className="broker-accounts">
      <div className="broker-section-heading"><div><strong>Account connections</strong><p>{accounts.length ? `${accounts.length} configured · connection status expires after 15 minutes` : 'No account aliases configured'}</p></div><button className="icon-button" aria-label="Refresh broker accounts" disabled={loading || Boolean(busy)} onClick={() => run('refresh', async () => undefined)}><RefreshCw size={14} className={busy === 'refresh' ? 'spin' : ''} /></button></div>
      {loading ? <div className="broker-empty"><RefreshCw size={17} className="spin" />Loading broker state…</div> : accounts.length === 0 ? <div className="broker-empty"><Server size={20} /><div><strong>No broker is connected</strong><p>Add an account alias, provision its server-side credentials, then run a real connection check. Mocked tests never set this state.</p></div></div> : <div className="strategy-table-wrap"><table className="data-table"><thead><tr><th>ACCOUNT</th><th>PLATFORM / SERVER</th><th>CONNECTION</th><th>LIMITS</th><th>ROUTING</th><th>ACTIONS</th></tr></thead><tbody>{accounts.map((item) => <tr key={item.id}><td><strong>{item.alias}</strong><small className="table-subline">{item.broker.replace('_', ' ')} · {item.environment.toUpperCase()}</small></td><td><span className="mono">{item.platform.toUpperCase()}</span><small className="table-subline">{item.server || (item.environment === 'demo' ? 'demo.ctraderapi.com:5035' : 'live.ctraderapi.com:5035')}</small></td><td><span className={`order-status order-status--${item.connected ? 'filled' : item.lastError ? 'rejected' : 'pending_approval'}`}>{item.connected ? 'connected' : item.status.replaceAll('_', ' ')}</span>{item.lastSnapshot && <small className="table-subline">Account {item.lastSnapshot.accountId} · {item.lastSnapshot.currency}</small>}{item.lastError && <small className="table-subline negative">{item.lastError}</small>}{item.missingCredentialKeys.length > 0 && <small className="table-subline">Missing: {item.missingCredentialKeys.join(', ')}</small>}</td><td><span className="mono">{item.maxOrderVolumeLots} lots</span><small className="table-subline">≤ {item.maxOrderNotional} · {item.maxDailyOrders}/day</small></td><td>{item.environment === 'live' ? <span className="position-warning"><LockKeyhole size={12} />Locked</span> : <span className={item.routingEnabled ? 'position-ok' : ''}>{item.routingEnabled ? 'Demo enabled' : 'Disabled'}</span>}</td><td><div className="broker-row-actions"><button className="button button--secondary" disabled={Boolean(busy)} onClick={() => run(`check-${item.id}`, () => api.checkBrokerConnection(item.id), item.environment === 'live' ? 'Live account checked read-only · routing remains locked' : 'Broker-demo connection verified')}><Cable size={12} />{busy === `check-${item.id}` ? 'Checking…' : item.environment === 'live' ? 'Read-only check' : 'Check connection'}</button>{item.environment === 'demo' && <button className="button button--secondary" disabled={Boolean(busy) || (!item.configuredRoutingFlag && (!item.connected || !capabilities?.demoExecutionEnabled))} onClick={() => run(`route-${item.id}`, () => api.setBrokerRouting(item.id, !item.configuredRoutingFlag), item.configuredRoutingFlag ? 'Broker-demo routing disabled' : 'Broker-demo routing enabled')}><Unplug size={12} />{item.configuredRoutingFlag ? 'Disable' : 'Enable demo'}</button>}</div></td></tr>)}</tbody></table></div>}
    </div>

    <div className="broker-order-workflow">
      <div className="broker-section-heading"><div><strong>Two-step broker-demo order</strong><p>Validation stores an intent only. Submission is a separate, explicit action.</p></div><span className="draft-badge">ADMIN ONLY</span></div>
      {demoAccounts.length === 0 ? <div className="broker-empty"><LockKeyhole size={18} />Configure a broker-demo account to validate an order.</div> : <form className="broker-intent-form" onSubmit={validate}>
        <label>Demo account<select value={selectedAccount} onChange={(event) => { setSelectedAccount(event.target.value); setValidated(null); setIntentId(clientOrderId()) }}>{demoAccounts.map((item) => <option value={item.id} key={item.id}>{item.alias} · {item.platform.toUpperCase()}</option>)}</select></label>
        <label>Symbol<input required maxLength={24} value={symbol} onChange={(event) => { setSymbol(event.target.value.toUpperCase()); setValidated(null) }} /></label>
        <label>Side<select value={side} onChange={(event) => { setSide(event.target.value as 'buy' | 'sell'); setValidated(null) }}><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
        <label>Volume (lots)<input required type="number" min="0.000001" max={account?.maxOrderVolumeLots} step="0.001" value={volume} onChange={(event) => { setVolume(event.target.value); setValidated(null) }} /></label>
        <label>Client order ID<input required readOnly value={intentId} /></label>
        <button className="button button--secondary" disabled={Boolean(busy) || !account?.connected}>{busy === 'validate' ? 'Validating…' : '1 · Validate & persist intent'}</button>
      </form>}
      {validated && <div className="broker-confirmation"><div><CheckCircle2 size={18} /><div><strong>Intent validated · no external order sent</strong><p>{validated.side.toUpperCase()} {validated.volumeLots} {validated.symbol} · indicative {validated.referencePrice} · estimated notional {validated.estimatedNotional} {validated.notionalCurrency}</p><code>{validated.clientOrderId}</code></div></div><label>Type <strong>{confirmationPhrase}</strong> to authorize this one demo submission<input autoComplete="off" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} placeholder={confirmationPhrase} /></label><button className="button button--primary" disabled={confirmation !== confirmationPhrase || busy === 'submit' || !account?.routingEnabled} onClick={submit}><Send size={13} />{busy === 'submit' ? 'Submitting once…' : '2 · Submit broker-demo order'}</button></div>}
    </div>

    <div className="broker-order-history">
      <div className="broker-section-heading"><div><strong>External order intents & reconciliation</strong><p>Unknown outcomes require lookup by client order ID; there is no automatic resubmission.</p></div><span>{orders.length} RECORDS</span></div>
      {orders.length === 0 ? <div className="broker-empty"><Check size={18} />No external broker order intents. Paper orders are listed separately above.</div> : <div className="strategy-table-wrap"><table className="data-table"><thead><tr><th>CLIENT ORDER</th><th>INTENT</th><th>STATUS</th><th>BROKER RESULT</th><th>EXTERNAL ROUTE</th><th>RECONCILIATION</th></tr></thead><tbody>{orders.map((order) => <tr key={order.id}><td><strong className="mono">{order.clientOrderId}</strong><small className="table-subline">{new Date(order.createdAt).toLocaleString()}</small></td><td>{order.side.toUpperCase()} {order.volumeLots} <strong>{order.symbol}</strong><small className="table-subline">{order.environment.toUpperCase()} · v{order.accountVersion}</small></td><td><span className={`order-status order-status--${order.status}`}>{order.status.replaceAll('_', ' ')}</span>{order.error && <small className="table-subline negative">{order.error}</small>}</td><td>{order.brokerOrderId ? <><span className="mono">Order {order.brokerOrderId}</span><small className="table-subline">{order.executionPrice ? `@ ${order.executionPrice}` : 'No execution price'}{order.executedVolumeLots !== null ? ` · ${order.executedVolumeLots} lots` : ''}</small></> : <span>—</span>}</td><td><span className={order.externalOrderSent === null ? 'position-warning' : ''}>{order.externalOrderSent === null ? 'Unknown · do not retry' : order.externalOrderSent ? 'Demo sent' : 'Not sent'}</span><small className="table-subline">Live sent: {order.liveOrderSent ? 'YES' : 'NO'}</small></td><td>{order.submissionAttempted ? <button className="button button--secondary" disabled={Boolean(busy)} onClick={() => run(`reconcile-${order.id}`, () => api.reconcileBrokerOrder(order.id), 'Broker reconciliation completed')}><RefreshCw size={12} className={busy === `reconcile-${order.id}` ? 'spin' : ''} />Reconcile</button> : <span>Validation only</span>}</td></tr>)}</tbody></table></div>}
    </div>
  </section>
}
