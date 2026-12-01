# Live Forward Experiment Protocol (Pre-registration)

- **Experiment Start Date**: 2026-12-01 08:00 KST (Full Paired Run from 09:00 KST)
- **Target Minimum Horizon**: 30–60 Trading Days (2026-12-01 ~ 2027-02)
- **Prompt Version**: `v2-alpha-filter` (`prompts/v2-alpha-filter.md`)

## 1. Research Questions
1. Can a real-time, look-ahead-free LLM trading agent outperform a deterministic rule-based quantitative system (`leeyonsei78/stock-monitor`: investor flow 30% + technical indicators 70%) when executed simultaneously at fixed hourly timestamps?
2. Does the LLM agent's advantage differ across evaluation horizons (1-hour intraday, 1-trading-day close, 3-trading-day close) and market regimes (bull, sideways, bear)?
3. How much of the performance difference stems from **selection alpha within an identical universe** (Track B: fixed 50 tickers) versus **cross-market context expansion** (Track A: full market)?

## 2. Experimental Arms
- **Treatment A (`LLM-Full`, Track A)**: Hourly selection of 5 tickers from the full KR/US market (`매수(분할)` or `관망`), incorporating real-time news, investor flow, and overheating filters (`+4%` intraday surge exclusion).
- **Treatment B (`LLM-Fixed50`, Track B)**: Hourly selection of 5 tickers strictly constrained to the fixed 50-ticker universe (`universe_50.json`: 45 KOSPI + 5 KOSDAQ).
- **Control (`Quant-Baseline`)**: `leeyonsei78/stock-monitor`, triggered simultaneously via `workflow_dispatch` on weekdays `09:00–15:00 KST`. Evaluated both on the **fixed 50-ticker subset** (1:1 comparison with Track B) and on its **full dynamic scan** (50 watchlist + top-volume scan, comparison with Track A).
- **Market Benchmarks**: KOSPI (`KS11`), KOSDAQ (`KQ11`), S&P 500 (`^GSPC`), NASDAQ (`^IXIC`).

## 3. Evaluation Metrics & Guardrails (Fixed Before Data Accumulation)
- **Prompt Freeze Policy (Anti-Version Drift)**: The frozen protocol prompt (`v2-alpha-filter`) must remain unchanged throughout the primary evaluation window. Any rule refinements are logged as a separate ablation arm (`v3+`).
- **Horizon Priority**: Primary performance evaluation relies on **1-trading-day and 3-trading-day closing returns net of transaction costs** (to avoid intraday slippage and turnover distortion); 1-hour checkpoints serve as a secondary signal-responsiveness metric.
- **Portfolio vs. Directional Accounting**:
  - *Strict Directional Accuracy*: Percentage of picks achieving strictly positive return (`> 0.00%`) for `매수(분할)` or non-positive (`<= 0.00%`) for `관망`; flat (`0.00%`) counts as a miss.
  - *Portfolio Return Accounting*: `관망` (Hold/Cash) positions contribute `0.00%` return (no market exposure) when computing portfolio return, Sharpe ratio, and MDD.
- **Transaction-Cost-Adjusted Hit Rate**: Return exceeding round-trip friction threshold (`> +0.20%` for KR equities).
- **Benchmark-Adjusted Excess Return (Alpha)**: `Portfolio Mean Return - Market Index Return` over the exact same window.
- **Corporate Action & Halt Handling**: If a ticker in `universe_50.json` is halted, delisted, or merged during the horizon, its return is frozen at the last traded close (0% during halt) and documented in the daily log rather than silently dropped.
- **Multi-Horizon Verification**:
  - `1h`: Next hourly checkpoint (`10:00–16:00 KST` for KR; `22:00–06:00 KST` for US).
  - `1d`: Next trading day's official closing price.
  - `3d`: 3rd trading day's official closing price.
- **Risk-Adjusted & Weekly Metrics**: Sharpe ratio, Maximum Drawdown (MDD), and weekly regime-stratified summaries (`📊-주간-주식-실험-성적표`).

## 4. Reproducibility & Integrity Guarantees
- Every hourly run logs exact KST timestamps, market index levels, `stock-monitor` GitHub Actions run URL, and all Track A/B picks with prices in `data/research_log.jsonl`.
- Daily snapshots are committed to `leeyonsei78/stock_analyzer` (`main`) at market close (`16:00 KST` / `06:00 KST`), establishing an immutable public Git timestamp trail against look-ahead bias or post-hoc p-hacking.
