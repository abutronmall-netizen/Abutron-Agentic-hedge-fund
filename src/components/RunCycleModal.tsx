import { useEffect, useRef, useState } from 'react'
import { ArrowRight, Check, CheckCircle2, Clock3, Database, FlaskConical, Play, ShieldCheck, Sparkles } from 'lucide-react'
import { Modal } from './Modal'

export function RunCycleModal({ onClose, onComplete, onView }: { onClose: () => void; onComplete: (tested: number, promoted: number) => void; onView: () => void }) {
  const [stage, setStage] = useState<'configure' | 'running' | 'complete'>('configure')
  const [count, setCount] = useState(24)
  const validated = Math.max(1, Math.round(count * 0.29))
  const promoted = Math.min(validated, Math.max(1, Math.round(count / 8)))
  const [progress, setProgress] = useState(0)
  const completed = useRef(false)
  useEffect(() => {
    if (stage !== 'running') return
    const timer = window.setInterval(() => setProgress((value) => Math.min(100, value + 4)), 130)
    return () => window.clearInterval(timer)
  }, [stage])
  useEffect(() => {
    if (progress >= 100 && stage === 'running' && !completed.current) {
      completed.current = true
      setStage('complete')
      onComplete(count, promoted)
    }
  }, [progress, stage, onComplete, count, promoted])
  const pipelineIndex = progress < 28 ? 0 : progress < 60 ? 1 : progress < 85 ? 2 : 3
  return <Modal onClose={onClose} label="Run research cycle" className="cycle-modal" closeDisabled={stage === 'running'}>
    {stage === 'configure' && <><div className="modal-symbol"><Sparkles size={23} /></div><span className="modal-eyebrow">NIGHTLY RESEARCH AGENT</span><h2>Start a research cycle</h2><p className="modal-intro">Generate hypotheses, test them honestly, and let the evidence decide what survives.</p>
      <div className="cycle-config">
        <label>Research universe<button>US liquid equities <span>2,418 instruments</span></button></label>
        <div className="config-row"><label>Data snapshot<button><Database size={14} />03 Dec 2026 · Sealed</button></label><label>Execution model<button>5 bps + slippage</button></label></div>
        <div className="hypothesis-control"><div><label htmlFor="hypotheses">Hypotheses to test</label><strong>{count}</strong></div><input id="hypotheses" type="range" min="8" max="48" step="8" value={count} onChange={(event) => setCount(Number(event.target.value))} /><div><span>8 · Focused</span><span>48 · Broad search</span></div></div>
        <div className="config-checks"><span><Check size={12} />Walk-forward validation</span><span><Check size={12} />Sealed holdout</span><span><Check size={12} />All risk guards</span></div>
      </div>
      <div className="modal-note"><ShieldCheck size={15} /><span>This cycle uses simulated data and cannot place live trades.</span></div>
      <div className="modal-footer"><span><Clock3 size={13} />Estimated runtime: {Math.max(1, Math.round(count / 12))}–{Math.max(2, Math.round(count / 8))} min</span><button className="button button--primary" onClick={() => setStage('running')}><Play size={14} fill="currentColor" />Start cycle</button></div>
    </>}
    {stage === 'running' && <div className="cycle-running"><div className="agent-orbit"><span /><span /><FlaskConical size={28} /></div><span className="modal-eyebrow">CYCLE #049 IN PROGRESS</span><h2>Testing ideas. Following evidence.</h2><p>Most candidates will fail. That’s the process working.</p><div className="run-progress-head"><span>{['Generating hypotheses', 'Running honest backtests', 'Validating on unseen data', 'Applying risk guardrails'][pipelineIndex]}</span><strong>{progress}%</strong></div><div className="run-progress"><i style={{ width: `${progress}%` }} /></div><div className="running-steps">{['Generate', 'Backtest', 'Validate', 'Risk guard'].map((label, index) => <div className={index < pipelineIndex ? 'done' : index === pipelineIndex ? 'active' : ''} key={label}><span>{index < pipelineIndex ? <Check size={12} /> : index + 1}</span><small>{label}</small></div>)}</div><div className="run-console"><span>{progress < 30 ? '› Generating parameter combinations…' : progress < 60 ? `› ${Math.min(count, Math.round(progress / 100 * count))} of ${count} backtests complete` : progress < 85 ? '› Scoring sealed validation windows…' : '› Enforcing portfolio risk policy…'}</span><i /></div></div>}
    {stage === 'complete' && <div className="cycle-complete-view"><div className="success-seal"><CheckCircle2 size={32} /></div><span className="modal-eyebrow">CYCLE #049 COMPLETE</span><h2>The evidence is in.</h2><p>{count} hypotheses tested. Only the candidates that cleared every gate moved forward.</p><div className="complete-stats"><div><strong>{count}</strong><span>TESTED</span></div><div><strong>{validated}</strong><span>VALIDATED</span></div><div><strong className="positive">{promoted}</strong><span>PROMOTED</span></div><div><strong>{count - promoted}</strong><span>REJECTED</span></div></div><div className="completion-note"><ShieldCheck size={17} /><span><strong>All guardrails enforced</strong><small>{promoted} {promoted === 1 ? 'candidate' : 'candidates'} added to the demo research queue</small></span></div><div className="modal-footer"><button className="button button--secondary" onClick={onClose}>Close</button><button className="button button--primary" onClick={onView}>Review cycle<ArrowRight size={14} /></button></div></div>}
  </Modal>
}
