import { useState } from 'react'
import { ArrowDownRight, ArrowRight, ArrowUpRight, Beaker, Check, CheckCircle2, ChevronRight, CircleDashed, Clock3, FlaskConical, Layers3, MoreHorizontal, Play, ShieldCheck, Sparkles, XCircle } from 'lucide-react'
import { chartData, strategies } from '../data'
import type { ActivityItem, Page, Strategy } from '../types'
import { PerformanceChart } from '../components/PerformanceChart'

const stats = [
  { label: 'Hypotheses tested', value: '24', note: 'overnight', icon: FlaskConical, trend: '+8 vs. prior cycle', direction: 'up' },
  { label: 'Passed validation', value: '3', note: '12.5% pass rate', icon: CheckCircle2, trend: '2 need review', direction: 'neutral' },
  { label: 'Median OOS Sharpe', value: '1.46', note: 'promoted only', icon: Layers3, trend: '+0.18 this week', direction: 'up' },
  { label: 'Rejected by risk', value: '5', note: 'guardrails working', icon: ShieldCheck, trend: '20.8% of runs', direction: 'down' },
]

export function Overview({ activity, onNavigate, onStrategy, onRun }: { activity: ActivityItem[]; onNavigate: (page: Page) => void; onStrategy: (strategy: Strategy) => void; onRun: () => void }) {
  const [range, setRange] = useState('1Y')
  const visibleData = range === '3M' ? chartData.slice(-5) : range === '6M' ? chartData.slice(-10) : chartData
  return (
    <div className="page-content overview-page">
      <div className="page-heading">
        <div><div className="eyebrow"><span /> WEDNESDAY, 03 DECEMBER</div><h1>Overnight research, reviewed.</h1><p>Your agent tested 24 hypotheses. Most didn’t make the cut — <strong>3 earned a closer look.</strong></p></div>
        <button className="button button--secondary heading-action" onClick={() => onNavigate('experiments')}>View cycle report<ArrowRight size={15} /></button>
      </div>

      <section className="stat-grid" aria-label="Research summary">
        {stats.map((stat) => {
          const Icon = stat.icon
          return <article className="stat-card" key={stat.label}>
            <div className="stat-card__label"><span>{stat.label}</span><Icon size={17} strokeWidth={1.6} /></div>
            <div className="stat-card__value">{stat.value}<small>{stat.note}</small></div>
            <div className={`stat-card__foot stat-card__foot--${stat.direction}`}>
              {stat.direction === 'up' ? <ArrowUpRight size={13} /> : stat.direction === 'down' ? <ArrowDownRight size={13} /> : <CircleDashed size={13} />}{stat.trend}
            </div>
          </article>
        })}
      </section>

      <div className="overview-grid">
        <div className="overview-main">
          <section className="card performance-card">
            <div className="card-header">
              <div><div className="card-title">Out-of-sample performance</div><p>Equal-weight demo portfolio · Net of modeled costs</p></div>
              <div className="segmented-control">{['3M', '6M', '1Y'].map((item) => <button key={item} className={range === item ? 'active' : ''} onClick={() => setRange(item)}>{item}</button>)}</div>
            </div>
            <div className="performance-summary">
              <div><strong>+12.4%</strong><span><ArrowUpRight size={12} /> 4.8% vs benchmark</span></div>
              <div className="chart-legend"><span><i className="legend-line legend-line--strategy" />Demo portfolio</span><span><i className="legend-line legend-line--benchmark" />S&P 500 benchmark</span></div>
            </div>
            <PerformanceChart data={visibleData} height={255} />
            <div className="phase-legend"><span><i className="phase-dot phase-dot--train" />TRAIN</span><span><i className="phase-dot phase-dot--validation" />VALIDATION</span><span><i className="phase-dot phase-dot--test" />UNSEEN TEST</span><small>No holdout data used for tuning</small></div>
          </section>

          <section className="card candidates-card">
            <div className="card-header"><div><div className="card-title">Promoted to demo</div><p>Strategies that survived validation and every risk gate</p></div><button className="text-button" onClick={() => onNavigate('strategies')}>All strategies<ArrowRight size={14} /></button></div>
            <div className="strategy-table-wrap">
              <table className="data-table strategy-table">
                <thead><tr><th>STRATEGY</th><th>OOS SHARPE</th><th>RETURN</th><th>MAX DD</th><th>STABILITY</th><th /></tr></thead>
                <tbody>{strategies.filter((strategy) => strategy.status === 'demo').map((strategy) => <tr key={strategy.id} onClick={() => onStrategy(strategy)}>
                  <td><div className="strategy-name-cell"><span className="strategy-glyph" style={{ background: `${strategy.color}16`, color: strategy.color }}><Beaker size={17} /></span><div><strong>{strategy.name}</strong><span>{strategy.code} · {strategy.version}</span></div></div></td>
                  <td className="mono strong">{strategy.sharpe.toFixed(2)}</td>
                  <td className="mono positive">+{strategy.annualReturn.toFixed(1)}%</td>
                  <td className="mono">{strategy.maxDrawdown.toFixed(1)}%</td>
                  <td><div className="stability-cell"><div className="mini-progress"><i style={{ width: `${strategy.stability}%` }} /></div><span className="mono">{strategy.stability}</span></div></td>
                  <td><button className="icon-btn row-action" aria-label={`Review ${strategy.name}`}><ChevronRight size={16} /></button></td>
                </tr>)}</tbody>
              </table>
            </div>
          </section>
        </div>

        <aside className="overview-side">
          <section className="cycle-card">
            <div className="cycle-card__head"><span><Sparkles size={14} /> NIGHTLY AGENT</span><span className="cycle-complete"><i /> COMPLETE</span></div>
            <div className="cycle-card__title"><div><small>RESEARCH CYCLE</small><h2>#048</h2></div><div className="cycle-ring"><svg viewBox="0 0 48 48"><circle cx="24" cy="24" r="20" /><circle className="cycle-ring__progress" cx="24" cy="24" r="20" /></svg><Check size={18} /></div></div>
            <p>Finished today at 04:16<br /><span>Duration 1h 46m</span></p>
            <div className="pipeline">
              <div><span className="pipeline-icon done"><Check size={12} /></span><div><strong>Generate</strong><small>24 hypotheses</small></div><em>24</em></div>
              <div><span className="pipeline-icon done"><Check size={12} /></span><div><strong>Backtest</strong><small>Costs & slippage included</small></div><em>24</em></div>
              <div><span className="pipeline-icon done"><Check size={12} /></span><div><strong>Validate</strong><small>Unseen data only</small></div><em>7</em></div>
              <div><span className="pipeline-icon done"><Check size={12} /></span><div><strong>Risk guard</strong><small>All limits enforced</small></div><em>3</em></div>
            </div>
            <button className="button cycle-report-button" onClick={() => onNavigate('experiments')}>View run report<ArrowRight size={14} /></button>
            <div className="next-run"><Clock3 size={13} /><span>Next run in <strong>18h 14m</strong></span><button onClick={onRun} aria-label="Run now"><Play size={12} /></button></div>
          </section>

          <section className="card activity-card">
            <div className="card-header"><div className="card-title">Latest agent activity</div><button className="icon-btn" onClick={() => onNavigate('activity')}><MoreHorizontal size={18} /></button></div>
            <div className="activity-list">{activity.slice(0, 4).map((item) => <div className="activity-item" key={item.id}>
              <span className={`activity-symbol activity-symbol--${item.type}`}>{item.type === 'success' ? <Check size={12} /> : item.type === 'reject' ? <XCircle size={13} /> : item.type === 'risk' ? <ShieldCheck size={13} /> : <Sparkles size={12} />}</span>
              <div><strong>{item.title}</strong><p>{item.detail}</p><small>{item.time}</small></div>
            </div>)}</div>
            <button className="activity-footer" onClick={() => onNavigate('activity')}>View full activity<ArrowRight size={13} /></button>
          </section>

          <section className="guardrail-note"><ShieldCheck size={20} /><div><strong>6 of 6 guardrails active</strong><p>Live trading is disabled at system level.</p></div><button onClick={() => onNavigate('risk')}><ChevronRight size={16} /></button></section>
        </aside>
      </div>
      <footer className="page-footer"><span><i /> Demo workspace</span><span>Simulated market data · Live routing hard-locked</span><span>ABUTRON v0.9.4</span></footer>
    </div>
  )
}
