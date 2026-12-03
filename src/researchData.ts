export interface ResearchSource {
  id: number
  title: string
  type: string
  date: string
  locator: string
  excerpt: string
  url?: string
  contentHash?: string
  validTime?: string | null
  recordedAt?: string
  cacheStatus?: string
}

export interface CompanyReport {
  ticker: string
  name: string
  sector: string
  price: number
  change: number
  stance: string
  conviction: number
  summary: string
  metrics: { label: string; value: string; note: string }[]
  bull: string[]
  bear: string[]
  sources: ResearchSource[]
}

const demoNotice = 'Illustrative demo excerpt — not a company disclosure or live market record.'

export const companyReports: CompanyReport[] = [
  {
    ticker: 'NVDA', name: 'NVIDIA Corporation', sector: 'Semiconductors · AI infrastructure', price: 182.44, change: 1.8,
    stance: 'Constructive', conviction: 72,
    summary: 'The committee sees continued support from accelerator demand and networking attach, but wants stronger evidence on supply normalization and customer concentration before increasing conviction.',
    metrics: [
      { label: 'REVENUE GROWTH', value: '+62.0%', note: 'Demo YoY estimate' }, { label: 'GROSS MARGIN', value: '73.4%', note: 'Illustrative period' },
      { label: 'FORWARD P/E', value: '38.2×', note: 'Demo consensus' }, { label: 'FREE CASH FLOW', value: '$28.4B', note: 'Illustrative TTM' },
    ],
    bull: ['Systems and networking attach broaden the opportunity beyond standalone accelerators.', 'High cash generation provides capacity for continued platform investment.'],
    bear: ['Customer concentration can amplify small changes in capital-expenditure plans.', 'A premium multiple leaves the thesis sensitive to supply normalization and margin compression.'],
    sources: [
      { id: 1, title: 'NVDA · Illustrative quarterly filing', type: 'COMPANY FILING', date: '28 Nov 2026', locator: 'Demo MD&A · paragraphs 4–9', excerpt: `Data-center demand remained the principal contributor in this simulated filing excerpt. Networking and full-system revenue represented a larger share of the illustrative mix, while supply lead times continued to normalize. ${demoNotice}` },
      { id: 2, title: 'NVDA · Simulated earnings call', type: 'TRANSCRIPT', date: '27 Nov 2026', locator: 'Demo Q&A · analyst question 3', excerpt: `Management commentary in this simulated transcript emphasized platform demand and systems attach. The analyst verification item is whether customer purchasing commitments translate into durable multi-period demand. ${demoNotice}` },
      { id: 3, title: 'US rates & liquidity · Demo series', type: 'MACRO DATA', date: '03 Dec 2026', locator: 'Sealed snapshot · rows 118–126', excerpt: `The illustrative rates series shows restrictive but stable financial conditions. The macro agent treats valuation duration as a headwind rather than a standalone directional signal. ${demoNotice}` },
      { id: 4, title: 'NVDA · Point-in-time market panel', type: 'MARKET DATA', date: '03 Dec 2026', locator: 'Demo daily series · 252 sessions', excerpt: `The simulated price panel remains above its long-run baseline with positive medium-term momentum. Crowding and gap sensitivity are elevated relative to the demo universe. ${demoNotice}` },
    ],
  },
  {
    ticker: 'MSFT', name: 'Microsoft Corporation', sector: 'Software · Cloud & AI platforms', price: 512.18, change: 0.7,
    stance: 'Constructive', conviction: 68,
    summary: 'Recurring cloud revenue and enterprise distribution support a constructive view, while the committee is watching AI infrastructure returns and the pace of Copilot monetization.',
    metrics: [
      { label: 'REVENUE GROWTH', value: '+17.8%', note: 'Demo YoY estimate' }, { label: 'GROSS MARGIN', value: '68.9%', note: 'Illustrative period' },
      { label: 'FORWARD P/E', value: '31.6×', note: 'Demo consensus' }, { label: 'FREE CASH FLOW', value: '$71.2B', note: 'Illustrative TTM' },
    ],
    bull: ['Enterprise distribution creates a broad adoption path for AI-enabled workflows.', 'Recurring revenue and cash generation reduce dependence on a single product cycle.'],
    bear: ['Infrastructure investment may precede monetization and pressure near-term returns.', 'Premium valuation requires durable cloud growth and disciplined capital allocation.'],
    sources: [
      { id: 1, title: 'MSFT · Illustrative quarterly filing', type: 'COMPANY FILING', date: '30 Oct 2026', locator: 'Demo segment note · paragraphs 2–7', excerpt: `The simulated filing excerpt shows broad cloud demand and a growing AI infrastructure footprint. The key verification item is the relationship between capital expenditure, utilization, and segment margins. ${demoNotice}` },
      { id: 2, title: 'MSFT · Simulated earnings call', type: 'TRANSCRIPT', date: '29 Oct 2026', locator: 'Demo Q&A · analyst question 5', excerpt: `Illustrative management commentary linked AI adoption to existing enterprise workflows. The committee wants cohort-level evidence of monetization rather than relying on aggregate adoption claims. ${demoNotice}` },
      { id: 3, title: 'US rates & liquidity · Demo series', type: 'MACRO DATA', date: '03 Dec 2026', locator: 'Sealed snapshot · rows 118–126', excerpt: `The illustrative macro panel is neutral for quality mega-cap cash flows but continues to penalize valuation duration when real yields rise. ${demoNotice}` },
      { id: 4, title: 'MSFT · Point-in-time market panel', type: 'MARKET DATA', date: '03 Dec 2026', locator: 'Demo daily series · 252 sessions', excerpt: `The simulated trend is constructive with lower realized volatility than the semiconductor cohort. Relative performance is positive but not extended against the demo universe. ${demoNotice}` },
    ],
  },
  {
    ticker: 'AVGO', name: 'Broadcom Inc.', sector: 'Semiconductors · Infrastructure software', price: 338.62, change: -0.4,
    stance: 'Needs review', conviction: 61,
    summary: 'Custom accelerators and networking provide a credible research thread, but agent disagreement is highest around customer concentration, integration execution, and valuation sensitivity.',
    metrics: [
      { label: 'REVENUE GROWTH', value: '+24.1%', note: 'Demo YoY estimate' }, { label: 'GROSS MARGIN', value: '67.2%', note: 'Illustrative period' },
      { label: 'FORWARD P/E', value: '34.8×', note: 'Demo consensus' }, { label: 'FREE CASH FLOW', value: '$22.6B', note: 'Illustrative TTM' },
    ],
    bull: ['Custom silicon and networking expose the thesis to multiple AI infrastructure spending paths.', 'Infrastructure software adds a recurring-revenue component to the demo model.'],
    bear: ['A concentrated customer base creates program-timing and negotiating-power risk.', 'Integration and leverage assumptions require verification before committee sponsorship.'],
    sources: [
      { id: 1, title: 'AVGO · Illustrative quarterly filing', type: 'COMPANY FILING', date: '19 Nov 2026', locator: 'Demo segment note · paragraphs 3–8', excerpt: `The simulated filing excerpt attributes infrastructure growth to custom accelerators and networking. Customer concentration and integration obligations remain explicit verification items. ${demoNotice}` },
      { id: 2, title: 'AVGO · Simulated earnings call', type: 'TRANSCRIPT', date: '18 Nov 2026', locator: 'Demo Q&A · analyst question 2', excerpt: `Illustrative commentary describes a broad custom-silicon pipeline. Agents flagged that pipeline commentary is not equivalent to recognized revenue and requires customer-level corroboration. ${demoNotice}` },
      { id: 3, title: 'US rates & liquidity · Demo series', type: 'MACRO DATA', date: '03 Dec 2026', locator: 'Sealed snapshot · rows 118–126', excerpt: `The demo macro regime is neutral to mildly restrictive. Balance-sheet sensitivity and valuation duration receive additional weight in this scenario. ${demoNotice}` },
      { id: 4, title: 'AVGO · Point-in-time market panel', type: 'MARKET DATA', date: '03 Dec 2026', locator: 'Demo daily series · 252 sessions', excerpt: `The simulated price series shows positive long-run momentum but weakening short-term breadth. This disagreement lowers the technical agent’s confidence. ${demoNotice}` },
    ],
  },
]

export const agentRoles = [
  { id: 'fundamental', name: 'Fundamental research', short: 'Fundamental', tool: 'Filings & statements', stance: 'Constructive', confidence: 84, sourceIds: [1, 2], summary: 'Cash generation and revenue durability support the thesis; valuation leaves less room for execution misses.' },
  { id: 'macro', name: 'Macro strategy', short: 'Macro', tool: 'Rates & liquidity', stance: 'Neutral', confidence: 65, sourceIds: [3], summary: 'Restrictive real rates are a valuation headwind, but the sealed demo series shows no systemic liquidity warning.' },
  { id: 'technical', name: 'Technical analysis', short: 'Technical', tool: 'Price & volume', stance: 'Constructive', confidence: 72, sourceIds: [4], summary: 'The long-run trend is constructive; crowding and short-term breadth prevent a higher-confidence reading.' },
  { id: 'sentiment', name: 'News & sentiment', short: 'Sentiment', tool: 'News & transcripts', stance: 'Cautious', confidence: 59, sourceIds: [2, 4], summary: 'Tone is favorable while expectations are elevated; the agent flags a risk that optimism is already priced in.' },
  { id: 'risk', name: 'Risk analysis', short: 'Risk', tool: 'Scenarios & limits', stance: 'Conditional', confidence: 88, sourceIds: [1, 3], summary: 'Further work is conditional on concentration, gap-risk scenarios, and an explicit thesis-invalidation trigger.' },
  { id: 'quant', name: 'Quant validation', short: 'Quant', tool: 'Walk-forward tests', stance: 'Validating', confidence: 77, sourceIds: [4], summary: 'The evidence supports additional research, not an automatic allocation. Holdout degradation remains within policy.' },
]
