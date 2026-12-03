import { useEffect, useMemo, useState } from 'react'
import { AlertCircle, ArrowRight, BarChart3, BookOpen, Bot, Check, CheckCircle2, ChevronRight, CircleDashed, Clock3, Database, Download, ExternalLink, FileSearch, FileText, Globe2, LineChart, MessageSquareText, Newspaper, Play, RefreshCw, Scale, ShieldCheck, Sparkles, UserCheck, WifiOff, X } from 'lucide-react'
import { agentRoles, companyReports, type ResearchSource } from '../researchData'
import { api, type ApiResearchRun } from '../api'
import { mapAgents, mapRunToReport, type DisplayAgent } from '../serverResearch'
import { Modal } from '../components/Modal'
import { ResearchRunModal } from '../components/ResearchRunModal'
import { CollaborationPanel } from '../components/CollaborationPanel'

const agentIcons = [BookOpen, Globe2, LineChart, Newspaper, ShieldCheck, BarChart3]
type BackendState = 'checking' | 'online' | 'offline'
type Approval = 'pending' | 'approved' | 'changes'

export function ResearchDesk({ onToast, initialTicker = 'NVDA' }: { onToast: (message: string) => void; initialTicker?: string }) {
  const [companyIndex, setCompanyIndex] = useState(() => Math.max(0, companyReports.findIndex((company) => company.ticker === initialTicker)))
  const [demoRunning, setDemoRunning] = useState(false)
  const [demoStep, setDemoStep] = useState(agentRoles.length)
  const [approval, setApproval] = useState<Approval>('pending')
  const [selectedSource, setSelectedSource] = useState<ResearchSource | null>(null)
  const [generatedAt, setGeneratedAt] = useState('04:20 UTC')
  const [backend, setBackend] = useState<BackendState>('checking')
  const [serverRun, setServerRun] = useState<ApiResearchRun | null>(null)
  const [researchRuns, setResearchRuns] = useState<ApiResearchRun[]>([])
  const [backendConfig, setBackendConfig] = useState<{ dataProvider: string; agentProvider: string } | null>(null)
  const [actionError, setActionError] = useState('')
  const [busy, setBusy] = useState(false)
  const [runModalOpen, setRunModalOpen] = useState(false)

  useEffect(() => {
    let active = true
    Promise.all([api.health(), api.config(), api.listResearch()]).then(([, config, runs]) => {
      if (!active) return
      setBackend('online')
      setBackendConfig(config)
      setResearchRuns(runs)
      const latest = initialTicker === 'NVDA' ? runs[0] : runs.find((run) => run.ticker === initialTicker)
      if (latest) setServerRun(latest)
    }).catch((error: Error) => {
      if (!active) return
      setBackend('offline')
      setActionError(`Backend offline: ${error.message}. Illustrative fixtures remain available; no persisted run was started.`)
    })
    return () => { active = false }
  }, [initialTicker])

  useEffect(() => {
    if (!serverRun || !['queued', 'running'].includes(serverRun.status)) return
    const timer = window.setInterval(() => {
      api.getResearch(serverRun.id).then((run) => {
        setServerRun(run)
        setResearchRuns((items) => [run, ...items.filter((item) => item.id !== run.id)])
        if (run.status === 'succeeded') onToast(`Research run ${run.id} completed and persisted`)
        if (run.status === 'failed') setActionError(run.error || 'Research run failed; inspect the persisted error before retrying.')
      }).catch((error: Error) => setActionError(`Live progress update failed: ${error.message}`))
    }, 700)
    return () => window.clearInterval(timer)
  }, [serverRun?.id, serverRun?.status, onToast])

  useEffect(() => {
    if (!demoRunning || serverRun) return
    if (demoStep >= agentRoles.length) {
      setDemoRunning(false)
      setGeneratedAt('Just now')
      return
    }
    const timer = window.setTimeout(() => setDemoStep((step) => step + 1), 650)
    return () => window.clearTimeout(timer)
  }, [demoRunning, demoStep, serverRun])

  useEffect(() => {
    if (serverRun?.approval === 'approved' || serverRun?.approval === 'changes') setApproval(serverRun.approval)
  }, [serverRun?.approval])

  const fixtureReport = companyReports[companyIndex]
  const report = serverRun ? mapRunToReport(serverRun) : fixtureReport
  const agents: DisplayAgent[] = serverRun ? mapAgents(serverRun) : agentRoles.map((agent) => ({ ...agent, status: 'complete' }))
  const serverActive = Boolean(serverRun && ['queued', 'running'].includes(serverRun.status))
  const running = demoRunning || serverActive || busy
  const isSimulated = serverRun ? ((serverRun.report.provider_metadata as { simulated?: boolean } | undefined)?.simulated ?? backendConfig?.dataProvider !== 'public') : true
  const runLabel = serverRun?.id ?? 'IC–014'

  const runCommittee = async (ticker: string, objective: string, asOf?: string) => {
    setApproval('pending')
    setActionError('')
    if (backend !== 'online') {
      const fixtureIndex = companyReports.findIndex((company) => company.ticker === ticker)
      if (fixtureIndex >= 0) setCompanyIndex(fixtureIndex)
      setServerRun(null)
      setDemoStep(0)
      setDemoRunning(true)
      onToast('Running the illustrative local committee — no API persistence')
      return
    }
    setBusy(true)
    try {
      const run = await api.startResearch(ticker, objective, asOf)
      setServerRun(run)
      setResearchRuns((items) => [run, ...items.filter((item) => item.id !== run.id)])
      setDemoRunning(false)
      onToast(`Persisted research run ${run.id} started with ${backendConfig?.dataProvider ?? 'configured'} data`)
    } catch (error) {
      setActionError(`Could not start persisted research: ${(error as Error).message}. No demo result was substituted.`)
    } finally { setBusy(false) }
  }

  const cancelRun = async () => {
    if (!serverRun) { setDemoRunning(false); setDemoStep(agentRoles.length); return }
    try { setServerRun(await api.cancelResearch(serverRun.id)); onToast('Research cancellation recorded') }
    catch (error) { setActionError((error as Error).message) }
  }

  const selectCompany = (index: number) => {
    if (running) return
    setCompanyIndex(index)
    setServerRun(null)
    setApproval('pending')
    setDemoStep(agentRoles.length)
    setGeneratedAt('04:20 UTC')
    setActionError('')
  }

  const decide = async (decision: Exclude<Approval, 'pending'>) => {
    setActionError('')
    if (serverRun) {
      try {
        const updated = await api.approveResearch(serverRun.id, decision, decision === 'approved' ? 'Sources and specialist disagreement reviewed in Research Desk.' : 'Source verification and a clearer invalidation trigger requested.')
        setServerRun(updated)
        setApproval(decision)
        onToast(decision === 'approved' ? 'Research approval persisted · no portfolio action taken' : 'Change request persisted to the research record')
      } catch (error) { setActionError(`Decision was not saved: ${(error as Error).message}`) }
    } else {
      setApproval(decision)
      onToast(decision === 'approved' ? 'Illustrative brief approved locally · no portfolio action taken' : 'Illustrative brief returned for changes')
    }
  }

  const citation = (id: number) => <button className="citation" key={id} onClick={() => setSelectedSource(report.sources.find((source) => source.id === id) ?? null)} aria-label={`Open source ${id}`}>{id}</button>
  const exportReport = () => {
    const artifact = serverRun ? { ...serverRun, approval, liveTrading: false } : { ...report, agentViews: agentRoles, approval, data: 'simulated-offline-fixture', liveTrading: false }
    const url = URL.createObjectURL(new Blob([JSON.stringify(artifact, null, 2)], { type: 'application/json' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${report.ticker.toLowerCase()}-${serverRun ? serverRun.id : 'demo'}-committee-brief.json`
    anchor.click()
    URL.revokeObjectURL(url)
    onToast('Committee brief exported with source and provenance metadata')
  }

  const exportIcPack = async () => {
    if (!serverRun || serverRun.status !== 'succeeded') return
    setBusy(true)
    try {
      const blob = await api.icPack(serverRun.id)
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `abutron-${serverRun.ticker}-${serverRun.id}-ic-pack.pdf`
      anchor.click()
      URL.revokeObjectURL(url)
      onToast('PDF investment-committee pack downloaded')
    } catch (error) { setActionError(`PDF export failed: ${(error as Error).message}`) } finally { setBusy(false) }
  }

  const completedAgents = agents.filter((agent) => agent.status === 'complete').length
  const snapshotLabel = serverRun ? (serverRun.data_snapshot || 'Sealing evidence…') : 'fixture_ic014 · offline demonstration'
  const modeLabel = serverRun ? `${isSimulated ? 'PERSISTED SIMULATION' : 'PUBLIC DATA'} · ${serverRun.provider.toUpperCase()}` : backend === 'online' ? 'ILLUSTRATIVE FIXTURE' : 'OFFLINE FIXTURE'
  const qualityWarnings = serverRun && Array.isArray(serverRun.report.data_quality_warnings) ? serverRun.report.data_quality_warnings.filter((item): item is string => typeof item === 'string') : []
  const companyTabs = useMemo(() => companyReports.map((company, index) => <button key={company.ticker} disabled={running} className={!serverRun && companyIndex === index ? 'active' : ''} onClick={() => selectCompany(index)}><strong>{company.ticker}</strong><span>{company.name.replace(' Corporation', '').replace(' Inc.', '')}</span></button>), [companyIndex, running, serverRun])

  return <div className="page-content research-page">
    <div className="page-heading"><div><div className="eyebrow"><span /> EVIDENCE BEFORE OPINION</div><h1>An investment committee, on demand.</h1><p>Specialist agents investigate independently, surface disagreement, and cite every material claim.</p></div><button className="button button--primary heading-action" onClick={() => setRunModalOpen(true)} disabled={running}>{running ? <><span className="button-spinner" />Committee running</> : <><Play size={14} fill="currentColor" />New research run</>}</button></div>

    <div className={`backend-notice backend-notice--${backend}`}><span>{backend === 'online' ? <Database size={13} /> : <WifiOff size={13} />}{backend === 'checking' ? 'Checking research API…' : backend === 'online' ? `Persistent API online · ${backendConfig?.dataProvider} data · ${backendConfig?.agentProvider} agents` : 'API disconnected · local illustrative mode only'}</span><small>{serverRun ? `${runLabel} · ${serverRun.status}` : 'Live trading is never available'}</small></div>
    {actionError && <div className="inline-error" role="alert"><AlertCircle size={15} /><span>{actionError}</span><button onClick={() => setActionError('')} aria-label="Dismiss error">×</button></div>}
    {qualityWarnings.length > 0 && <div className="data-quality-notice"><AlertCircle size={15} /><div><strong>Evidence quality and temporal limitations</strong>{qualityWarnings.map((warning) => <p key={warning}>{warning}</p>)}</div></div>}
    <div className="research-context-bar"><div className="company-tabs">{companyTabs}</div><div className="research-snapshot"><Database size={13} /><span>{snapshotLabel}</span><i />{modeLabel}</div></div>

    <div className="research-layout">
      <div className="research-main">
        <section className="card company-brief">
          <div className="company-brief__head"><div className="company-identity"><span className="ticker-mark">{report.ticker.slice(0, 2)}</span><div><span>{report.sector}</span><h2>{report.name} <small>{report.ticker}</small></h2></div></div><div className="company-quote"><strong>${report.price.toFixed(2)}</strong><span className={report.change >= 0 ? 'positive' : 'negative'}>{report.change >= 0 ? '+' : ''}{report.change.toFixed(1)}% <small>{isSimulated ? 'DEMO' : 'SNAPSHOT'}</small></span></div></div>
          <div className="committee-verdict"><div><span className={`verdict-dot verdict-dot--${report.stance === 'Needs review' || report.stance === 'Run failed' ? 'review' : 'constructive'}`} /><strong>{report.stance}</strong><span>Research lead synthesis</span></div><div className="conviction-score"><span>CONVICTION</span><strong>{report.conviction}<small>/100</small></strong><div><i style={{ width: `${report.conviction}%` }} /></div></div></div>
          <p className="research-thesis">{report.summary} {report.sources.length > 0 && citation(1)}{report.sources.length > 1 && citation(2)}</p>
          <div className="company-metrics">{report.metrics.map((metric, index) => <div key={metric.label}><span>{metric.label}{report.sources.length > 0 && citation(index === 2 && report.sources.length > 2 ? 3 : 1)}</span><strong>{metric.value}</strong><small>{metric.note}</small></div>)}</div>
          <div className="thesis-columns"><div className="thesis-column thesis-column--bull"><span><CheckCircle2 size={14} />SUPPORTING EVIDENCE</span>{report.bull.map((point, index) => <p key={`${point}-${index}`}>{point} {report.sources.length > index && citation(index + 1)}</p>)}</div><div className="thesis-column thesis-column--bear"><span><Scale size={14} />DISCONFIRMING EVIDENCE</span>{report.bear.map((point, index) => <p key={`${point}-${index}`}>{point} {report.sources.length > 0 && citation(index === 0 ? 1 : Math.min(3, report.sources.length))}</p>)}</div></div>
          <div className="brief-footer"><span><UserCheck size={13} />Prepared for analyst review — not an investment recommendation</span><div className="brief-export-actions">{serverRun?.status === 'succeeded' && <button disabled={busy} onClick={() => void exportIcPack()}><FileText size={13} />IC PDF</button>}<button onClick={exportReport}><Download size={13} />Export brief</button></div></div>
        </section>

        <section className="card agent-findings">
          <div className="card-header"><div><div className="card-title">Specialist findings</div><p>Bounded tools, independent context, visible disagreement</p></div><span className={`status-badge ${serverRun?.status === 'failed' ? 'status-badge--rejected' : 'status-badge--complete'}`}>{serverRun?.status === 'failed' ? 'RUN FAILED' : `${completedAgents} / ${agents.length} COMPLETE`}</span></div>
          <div className="agent-finding-list">{agents.map((agent, index) => {
            const Icon = agentIcons[index]
            const isComplete = agent.status === 'complete'
            const isActive = agent.status === 'running' || (!serverRun && demoRunning && index === demoStep)
            const failed = agent.status === 'failed'
            return <article className={`agent-finding ${isActive ? 'agent-finding--active' : ''} ${!isComplete && !isActive ? 'agent-finding--queued' : ''}`} key={agent.id}>
              <div className="agent-finding__role"><span className="agent-role-icon"><Icon size={17} /></span><div><strong>{agent.name}</strong><span><Bot size={10} />{agent.tool}</span></div></div>
              <div className="agent-finding__analysis">{isComplete || failed ? <><p>{agent.summary || (failed ? 'This specialist did not return a verified result.' : '')}</p>{isComplete && <div className="agent-evidence"><span className={`stance-pill stance-pill--${agent.stance.toLowerCase().replaceAll(' ', '-')}`}>{agent.stance}</span><span>Sources</span>{agent.sourceIds.map(citation)}</div>}</> : <p className="agent-working">{isActive ? <><RefreshCw size={12} />Reviewing approved sources and forming an independent view…</> : <><Clock3 size={12} />Waiting for the research lead to dispatch this workstream…</>}</p>}</div>
              <div className="agent-confidence"><span>{isComplete ? 'CONFIDENCE' : failed ? 'FAILED' : isActive ? 'RUNNING' : 'QUEUED'}</span><strong>{isComplete ? `${agent.confidence}%` : isActive ? <RefreshCw size={15} className="spin" /> : '—'}</strong>{isComplete && <div><i style={{ width: `${agent.confidence}%` }} /></div>}</div>
            </article>
          })}</div>
        </section>
        {serverRun && <CollaborationPanel run={serverRun} runs={researchRuns} onToast={onToast} onError={setActionError} />}
      </div>

      <aside className="research-side">
        <section className="committee-card">
          <div className="committee-card__head"><span><Sparkles size={14} />INVESTMENT COMMITTEE</span><span className={running ? 'committee-live' : ''}><i />{running ? 'RUNNING' : serverRun?.status === 'failed' ? 'FAILED' : serverRun?.status === 'cancelled' ? 'CANCELLED' : 'COMPLETE'}</span></div>
          <div className="committee-card__title"><div><small>RESEARCH RUN</small><h2 className={serverRun ? 'run-id' : ''}>{runLabel}</h2></div><span className="committee-lead"><Bot size={20} /></span></div>
          <p>{report.ticker} · {serverRun?.objective ?? 'Full company analysis'}<br />{serverRun?.as_of && <>Evidence cutoff {new Date(serverRun.as_of).toLocaleString()}<br /></>}<span>{serverRun?.completed_at ? `Completed ${new Date(serverRun.completed_at).toLocaleString()}` : serverRun ? `Created ${new Date(serverRun.created_at).toLocaleString()}` : `Illustrative run · ${generatedAt}`}</span></p>
          <div className="committee-network">{agents.map((agent, index) => {
            const Icon = agentIcons[index]
            const complete = agent.status === 'complete'
            const active = agent.status === 'running' || (!serverRun && demoRunning && index === demoStep)
            return <div key={agent.id} className={active ? 'active' : ''}><span className={`committee-node ${complete ? 'complete' : ''}`}>{complete ? <Check size={12} /> : <Icon size={12} />}</span><div><strong>{agent.short}</strong><small>{complete ? `${agent.confidence}% confidence` : active ? 'Investigating…' : agent.status}</small></div><em>{complete ? agent.stance : active ? <RefreshCw size={12} className="spin" /> : <CircleDashed size={12} />}</em></div>
          })}</div>
          <button className="button cycle-report-button" disabled={busy} onClick={running ? cancelRun : () => setRunModalOpen(true)}>{running ? 'Cancel research run' : 'Run committee again'}{running ? <X size={13} /> : <Play size={13} />}</button>
          <div className="committee-policy"><ShieldCheck size={12} />Read-only tools · No order route</div>
        </section>

        <section className={`card decision-card ${approval !== 'pending' ? 'decision-card--resolved' : ''}`}>
          <div className="card-header"><div><div className="card-title">Human decision</div><p>Agents recommend. People decide.</p></div><UserCheck size={18} /></div>
          {approval === 'pending' ? <><div className="decision-next"><span>PROPOSED NEXT STEP</span><strong>{serverRun?.status === 'failed' ? 'Resolve the failed workstream' : report.stance === 'Needs review' ? 'Resolve agent disagreement' : 'Advance to analyst verification'}</strong><p>Verify two source excerpts and define a thesis-invalidation trigger before any demo allocation review.</p></div><div className="verification-list"><div><Check size={12} />{completedAgents} specialist views recorded</div><div><Check size={12} />{report.sources.length} {isSimulated ? 'illustrative' : 'public-data'} sources attached</div><div><CircleDashed size={12} />Analyst sign-off required</div></div><div className="decision-actions"><button className="button button--secondary" disabled={Boolean(serverRun && serverRun.status !== 'succeeded')} onClick={() => decide('changes')}><X size={13} />Request changes</button><button className="button button--primary" disabled={Boolean(serverRun && serverRun.status !== 'succeeded')} onClick={() => decide('approved')}><Check size={13} />Approve brief</button></div></> : <div className="decision-resolution"><span className={approval === 'approved' ? 'resolution-icon' : 'resolution-icon resolution-icon--changes'}>{approval === 'approved' ? <UserCheck size={23} /> : <MessageSquareText size={23} />}</span><strong>{approval === 'approved' ? 'Brief approved for research record' : 'Changes requested'}</strong><p>{approval === 'approved' ? `Signed by the ${serverRun ? 'authenticated researcher' : 'local demo reviewer'} · No portfolio action was taken.` : 'Returned to the research lead for source verification and a clearer invalidation trigger.'}</p>{serverRun ? <small>Decision retained in the append-only approval history.</small> : <button className="text-button" onClick={() => setApproval('pending')}>Reset local demo decision<RefreshCw size={12} /></button>}</div>}
        </section>

        <section className="card source-library"><div className="card-header"><div><div className="card-title">Source library</div><p>Sentence-level traceability</p></div><FileSearch size={17} /></div><div>{report.sources.map((source) => <button key={source.id} onClick={() => setSelectedSource(source)}><span className="source-number">{source.id}</span><div><strong>{source.title}</strong><small>{source.type} · {source.locator}</small></div><ChevronRight size={13} /></button>)}</div><div className="source-disclaimer"><FileText size={12} />{isSimulated ? 'Illustrative demo artifacts—not company disclosures.' : 'Provider snapshots are hashed; verify original documents at source.'}</div></section>
      </aside>
    </div>
    <footer className="page-footer"><span><i /> Research only</span><span>{isSimulated ? 'Simulated sources' : 'Public-data snapshots'} · Human approval required · No trade execution</span><span>RUN {runLabel}</span></footer>

    {runModalOpen && <ResearchRunModal initialTicker={serverRun?.ticker ?? fixtureReport.ticker} online={backend === 'online'} dataProvider={backendConfig?.dataProvider} agentProvider={backendConfig?.agentProvider} onClose={() => setRunModalOpen(false)} onStart={(ticker, objective, asOf) => { setRunModalOpen(false); void runCommittee(ticker, objective, asOf) }} />}
    {selectedSource && <Modal onClose={() => setSelectedSource(null)} label="Research source" className="source-modal"><div className="modal-symbol"><FileText size={22} /></div><span className="modal-eyebrow">SOURCE {selectedSource.id} · {selectedSource.type}</span><h2>{selectedSource.title}</h2><p className="modal-intro">{selectedSource.date} · {selectedSource.locator}</p>{(selectedSource.validTime || selectedSource.recordedAt || selectedSource.cacheStatus) && <div className="temporal-evidence"><span>Valid time <strong>{selectedSource.validTime ? new Date(selectedSource.validTime).toLocaleString() : 'Not supplied'}</strong></span><span>Recorded time <strong>{selectedSource.recordedAt ? new Date(selectedSource.recordedAt).toLocaleString() : 'Legacy / not supplied'}</strong></span>{selectedSource.cacheStatus && <span>Cache <strong>{selectedSource.cacheStatus}</strong></span>}</div>}<div className="source-excerpt"><span>{isSimulated ? 'ILLUSTRATIVE DEMO EXCERPT' : 'SEALED PROVIDER EXCERPT'}</span><p>“{selectedSource.excerpt}”</p></div><div className="source-provenance"><div><Database size={14} /><span><strong>Sealed snapshot</strong><small>{serverRun?.data_snapshot || 'fixture_ic014'}</small></span></div><div><ShieldCheck size={14} /><span><strong>Content hash</strong><small>{selectedSource.contentHash ? `${selectedSource.contentHash.slice(0, 20)}…` : 'Fixture content · illustrative only'}</small></span></div></div><div className="modal-note"><FileSearch size={15} /><span>{isSimulated ? 'This citation opens illustrative text used by the local demo agents. It is not a live company document.' : 'This is a bounded provider excerpt. Use the original source link to verify context, units, and reporting period.'}</span></div><div className="modal-footer"><span>Used in committee run {runLabel}</span>{selectedSource.url && <a className="button button--secondary" href={selectedSource.url} target="_blank" rel="noreferrer">Original source<ExternalLink size={13} /></a>}<button className="button button--primary" onClick={() => setSelectedSource(null)}>Done<ArrowRight size={13} /></button></div></Modal>}
  </div>
}
