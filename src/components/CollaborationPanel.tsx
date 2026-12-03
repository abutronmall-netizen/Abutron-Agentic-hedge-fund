import { useEffect, useMemo, useState } from 'react'
import { Check, ClipboardCheck, GitCompareArrows, MessageSquareText, Plus, UserCheck } from 'lucide-react'
import { api, type ApiComment, type ApiResearchRun, type ApiReviewTask, type ApiRunComparison } from '../api'

type Tab = 'comments' | 'tasks' | 'comparisons'

export function CollaborationPanel({ run, runs, onToast, onError }: { run: ApiResearchRun; runs: ApiResearchRun[]; onToast: (message: string) => void; onError: (message: string) => void }) {
  const [tab, setTab] = useState<Tab>('comments')
  const [comments, setComments] = useState<ApiComment[]>([])
  const [tasks, setTasks] = useState<ApiReviewTask[]>([])
  const [comparisons, setComparisons] = useState<ApiRunComparison[]>([])
  const [comment, setComment] = useState('')
  const [title, setTitle] = useState('')
  const [assignee, setAssignee] = useState('')
  const [description, setDescription] = useState('')
  const [priority, setPriority] = useState('normal')
  const [comparisonName, setComparisonName] = useState('')
  const [rightRun, setRightRun] = useState('')
  const [selected, setSelected] = useState<ApiRunComparison | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const candidates = useMemo(() => runs.filter((item) => item.id !== run.id && item.status === 'succeeded'), [runs, run.id])

  useEffect(() => {
    let active = true
    setLoading(true)
    setSelected(null)
    Promise.all([api.comments(run.id), api.reviewTasks(run.id), api.comparisons()]).then(([commentRows, taskRows, comparisonRows]) => {
      if (!active) return
      setComments(commentRows)
      setTasks(taskRows)
      setComparisons(comparisonRows)
    }).catch((error: Error) => onError(`Collaboration data could not be loaded: ${error.message}`)).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [run.id])

  const submitComment = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!comment.trim()) return
    setBusy(true)
    try {
      const saved = await api.addComment(run.id, comment.trim())
      setComments((items) => [...items, saved])
      setComment('')
      onToast('Analyst comment persisted')
    } catch (error) { onError(`Comment was not saved: ${(error as Error).message}`) } finally { setBusy(false) }
  }

  const submitTask = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!title.trim() || !assignee.trim()) return
    setBusy(true)
    try {
      const saved = await api.createReviewTask(run.id, { title: title.trim(), description: description.trim(), assignee: assignee.trim(), priority })
      setTasks((items) => [saved, ...items])
      setTitle(''); setAssignee(''); setDescription(''); setPriority('normal')
      onToast(`Review task ${saved.id} assigned`)
    } catch (error) { onError(`Review task was not assigned: ${(error as Error).message}`) } finally { setBusy(false) }
  }

  const updateTask = async (task: ApiReviewTask, status: string) => {
    try {
      const updated = await api.updateReviewTask(task.id, status)
      setTasks((items) => items.map((item) => item.id === task.id ? updated : item))
      onToast(`Review task marked ${status.replace('_', ' ')}`)
    } catch (error) { onError(`Task status was not saved: ${(error as Error).message}`) }
  }

  const saveComparison = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!comparisonName.trim() || !rightRun) return
    setBusy(true)
    try {
      const saved = await api.saveComparison(comparisonName.trim(), run.id, rightRun)
      setComparisons((items) => [saved, ...items])
      setSelected(saved)
      setComparisonName('')
      onToast(`Comparison ${saved.id} saved`)
    } catch (error) { onError(`Comparison was not saved: ${(error as Error).message}`) } finally { setBusy(false) }
  }

  return <section className="card collaboration-panel">
    <div className="card-header"><div><div className="card-title">Analyst collaboration</div><p>Persistent review work for {run.id}</p></div><UserCheck size={18} /></div>
    <div className="collaboration-tabs" role="tablist" aria-label="Collaboration views">
      <button role="tab" aria-selected={tab === 'comments'} className={tab === 'comments' ? 'active' : ''} onClick={() => setTab('comments')}><MessageSquareText size={13} />Comments <span>{comments.length}</span></button>
      <button role="tab" aria-selected={tab === 'tasks'} className={tab === 'tasks' ? 'active' : ''} onClick={() => setTab('tasks')}><ClipboardCheck size={13} />Review tasks <span>{tasks.filter((task) => task.status !== 'done').length}</span></button>
      <button role="tab" aria-selected={tab === 'comparisons'} className={tab === 'comparisons' ? 'active' : ''} onClick={() => setTab('comparisons')}><GitCompareArrows size={13} />Saved comparisons <span>{comparisons.length}</span></button>
    </div>
    {loading ? <div className="collaboration-empty">Loading persistent collaboration records…</div> : <>
      {tab === 'comments' && <div className="collaboration-body" role="tabpanel" aria-label="Analyst comments">
        <div className="comment-list">{comments.length ? comments.map((item) => <article key={item.id}><div><strong>{item.author}</strong><time>{new Date(item.createdAt).toLocaleString()}</time></div><p>{item.body}</p></article>) : <div className="collaboration-empty">No analyst comments on this run yet.</div>}</div>
        <form className="comment-form" onSubmit={submitComment}><label htmlFor="analyst-comment">Add evidence or review context</label><textarea id="analyst-comment" aria-label="Analyst comment" rows={3} maxLength={5000} value={comment} onChange={(event) => setComment(event.target.value)} placeholder="Record a question, verification result, or committee note…" /><div><small>Comments are attributed and retained in the run workspace.</small><button className="button button--primary button--small" disabled={busy || !comment.trim()}><Plus size={13} />Add comment</button></div></form>
      </div>}
      {tab === 'tasks' && <div className="collaboration-body" role="tabpanel" aria-label="Assigned review tasks">
        <form className="task-form" onSubmit={submitTask}><div className="task-form-grid"><label>Review task<input aria-label="Review task title" value={title} maxLength={240} onChange={(event) => setTitle(event.target.value)} placeholder="e.g. Reconcile FY revenue" /></label><label>Assignee<input aria-label="Task assignee" value={assignee} maxLength={120} onChange={(event) => setAssignee(event.target.value)} placeholder="Analyst ID or email" /></label><label>Priority<select aria-label="Task priority" value={priority} onChange={(event) => setPriority(event.target.value)}><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option><option value="urgent">Urgent</option></select></label></div><label>Verification instructions<textarea aria-label="Task description" rows={2} maxLength={5000} value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Define what must be checked and what evidence closes the task…" /></label><button className="button button--secondary button--small" disabled={busy || !title.trim() || !assignee.trim()}><Plus size={13} />Assign review task</button></form>
        <div className="task-list">{tasks.map((task) => <article key={task.id}><div><span className={`task-priority task-priority--${task.priority}`}>{task.priority}</span><strong>{task.title}</strong><small>{task.assignee} · {task.id}</small></div><p>{task.description || 'No additional instructions.'}</p><select aria-label={`Update status for ${task.title}`} value={task.status} onChange={(event) => void updateTask(task, event.target.value)}><option value="open">Open</option><option value="in_progress">In progress</option><option value="blocked">Blocked</option><option value="done">Done</option></select></article>)}{!tasks.length && <div className="collaboration-empty">No assigned review tasks. Create one with explicit verification instructions.</div>}</div>
      </div>}
      {tab === 'comparisons' && <div className="collaboration-body" role="tabpanel" aria-label="Saved run comparisons">
        <form className="comparison-form" onSubmit={saveComparison}><label>Comparison name<input aria-label="Comparison name" value={comparisonName} maxLength={160} onChange={(event) => setComparisonName(event.target.value)} placeholder="e.g. Pre/post revision review" /></label><label>Compare with run<select aria-label="Compare with run" value={rightRun} onChange={(event) => setRightRun(event.target.value)}><option value="">Select a completed run</option>{candidates.map((item) => <option key={item.id} value={item.id}>{item.ticker} · {item.id} · {new Date(item.created_at).toLocaleDateString()}</option>)}</select></label><button className="button button--primary button--small" disabled={busy || !comparisonName.trim() || !rightRun}><GitCompareArrows size={13} />Save comparison</button></form>
        <div className="comparison-layout"><div className="saved-comparison-list">{comparisons.map((item) => <button className={selected?.id === item.id ? 'active' : ''} key={item.id} onClick={() => setSelected(item)}><strong>{item.name}</strong><span>{item.result.tickers.join(' / ')} · {new Date(item.createdAt).toLocaleDateString()}</span></button>)}{!comparisons.length && <div className="collaboration-empty">Saved comparisons remain available after reload.</div>}</div>{selected && <div className="comparison-result"><div><span>{selected.leftRunId}</span><GitCompareArrows size={14} /><span>{selected.rightRunId}</span></div><p>{selected.result.metricChanges.length} changed display metrics · ${selected.result.costDeltaUsd.toFixed(6)} cost delta</p>{selected.result.agentChanges.filter((agent) => agent.summaryChanged || agent.confidenceDelta).map((agent) => <article key={agent.role}><strong>{agent.role}</strong><span>{agent.leftStance} → {agent.rightStance}</span><small>{agent.confidenceDelta === null ? 'No paired confidence' : `${agent.confidenceDelta >= 0 ? '+' : ''}${agent.confidenceDelta} confidence`}</small></article>)}{!selected.result.agentChanges.some((agent) => agent.summaryChanged || agent.confidenceDelta) && <div className="comparison-unchanged"><Check size={13} />No specialist summary or confidence changes</div>}<small>{selected.result.warning}</small></div>}</div>
      </div>}
    </>}
  </section>
}
