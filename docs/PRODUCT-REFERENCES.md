# Product reference notes

This document records how the supplied research influenced Abutron’s design. External claims, assets under management, and performance figures were **not** imported into the application. Default company metrics, filings, transcripts, positions, and market records are illustrative. Separately labeled public-provider runs may contain retrieved SEC/Stooq/FRED evidence; they are never mixed silently with fixtures.

## Primary patterns reviewed

| Reference | Product pattern applied in Abutron |
| --- | --- |
| [Tauric Research / TradingAgents](https://github.com/tauricresearch/tradingagents) | Specialist equity, macro, quant, and risk roles; bounded tools; research plans; source-marked figures; explicit no-trade boundary. |
| [Tauric API documentation](https://docs.tauric.ai/) | Separation of market, filing, macro, and news tools; reproducible research runs; point-in-time data framing. |
| [TradeTrap](https://arxiv.org/html/2512.02261v1) | Reliability boundaries across market intelligence, strategy formulation, memory/ledger state, and execution; recognition that local failures can propagate through a decision loop. |
| [StackAI — multi-strategy operations and governance](https://www.stackai.com/insights/agentic-ai-in-multi-strategy-hedge-fund-operations-practical-use-cases-automation-and-governance-for-bam-style-platforms) | Read-only tools, human approval, evidence packaging, permission-aware retrieval, exception queues, and draft risk narratives pending sign-off. |
| [BattleFin — agents for investment research](https://www.battlefin.com/the-ai-inflection-point/how-hedge-funds-can-use-ai-agents-to-accelerate-investment-research) | Data discovery, research, analysis, validation, and reporting as separate concerns; conflicting signals and unanswered questions remain visible. |
| [Hebbia — financial research platforms](https://www.hebbia.com/resources/financial-research-platforms) | Exact-source traceability and reviewable evidence rather than uncited generated conclusions. |
| [Powabase — agentic AI hedge funds](https://powabase.ai/blog/agentic-ai-hedge-funds-how-quant-firms-deploy-ai-agents/) | Research throughput, specialist roles, verifier/critic patterns, and per-run observability. |
| [Agentic Hedge](https://agentic-hedge.com/) | Multi-agent role taxonomy spanning technical, macro, fundamental, sentiment, and risk analysis. Autonomous execution and performance marketing were deliberately not adopted. |
| [cyber-prags / Agentic-AI-Hedge-Fund](https://github.com/cyber-prags/Agentic-AI-Hedge-Fund) | Financial data, news sentiment, macroeconomic, technical, quantitative strategy, and portfolio-analysis workstreams. |

## Additional supplied background

The following links were also supplied as background for the product direction:

- [StackAI for hedge funds](https://www.stackai.com/solutions/hedge-funds)
- [CV5 Capital — how hedge funds are using agentic AI](https://www.cv5capital.io/insights/how-hedge-funds-are-using-agentic-ai)
- [ABI Analytics — Hedge Fund Agentic AI](https://www.abianalytics.com/Hedge_Fund_Agentic_AI.html)
- [The Hedge Fund Journal — AI driving alpha](https://thehedgefundjournal.com/how-is-ai-driving-alpha-at-hedge-funds-globally-transient-ai/)
- [Hierarchical agent architecture paper](https://digitalcommons.kennesaw.edu/cgi/viewcontent.cgi?article=1002&context=cognoconproceedings)
- [Structure Web Works — AI operating system for a hedge fund](https://structurewebworks.com/blog/ai-operating-system-for-a-hedge-fund)
- [Hebbia — AI for hedge funds](https://www.hebbia.com/resources/ai-for-hedge-funds)
- [MarketMaker — TradingAgents framework](https://marketmaker.cc/blog/tradingagents-multi-agent-framework/)
- [Powabase — agentic trading strategy guide](https://powabase.ai/blog/agentic-ai-trading-strategy-a-step-by-step-guide/)
- [StackAI — fundamental equity research and portfolio management](https://www.stackai.com/insights/how-agentic-ai-can-revolutionize-fundamental-equity-research-and-portfolio-management-at-lone-pine-capital)
- [Tauric](https://tauric.ai/)
- [Assistents — AI agent for trading strategy](https://assistents.ai/blogs/ai-agent-for-trading-strategy)

## Deliberate product decisions

1. **Research first, never autonomous broker execution.** Broker credentials remain outside agent tools; external demo orders require a separate validated admin workflow, and live routing is hard-locked.
2. **Evidence stays attached.** Material claims in the committee brief expose numbered source excerpts and snapshot metadata.
3. **Disagreement is a first-class output.** Agents do not collapse into an artificial unanimous recommendation.
4. **Humans own consequential decisions.** Committee briefs and risk commentary require explicit human review; approval never creates an order.
5. **Computation beats generated numerics.** Backtest metrics and scenario impacts are computed by deterministic TypeScript or Python code, not generated narrative.
6. **Simulation is labeled.** Fixture runs and deterministic reference agents are illustrative. A separately configured OpenAI-compatible provider is a real server-side integration, but this workspace verified it with mocked transport rather than claiming a hosted-model result.
7. **Failure boundaries are visible.** Source integrity, instruction isolation, append-only state, and execution containment appear in the Risk Guard rather than being implicit implementation details.
