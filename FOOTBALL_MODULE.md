# Football module (v20)

The Fútbol tab is a separate exploratory workflow inside the iPhone PWA. It does not reuse basketball statistics or the basketball prediction engine.

## Data sources

- **API-Football v3** supplies league catalogues and completed 90-minute FT results. The backend reads `API_FOOTBALL_KEY` or the existing `APISPORTS_KEY` Render environment variable. The API key is never shown to the browser.
- **OddsPapi** supplies football fixtures and live decimal prices. Football is `sportId=10`; basketball remains `sportId=11`. The adapter checks whether the current subscription includes football before spending odds calls.

A valid API-Sports key does not prove that the account has access to the Football API product. The UI checks the actual status and shows provider errors. OddsPapi entitlement is separately checked.

## Model and supported markets

The initial model uses a recency-weighted Poisson scoreline distribution with regularized home/away attack and defence rates. It requires at least 80 completed matches in the exact competition and 12 prior matches for each team. It uses a 900-day window and a full 24-hour availability buffer before kickoff.

It supports full-time 1X2, both teams to score, and full-time totals with half-goal lines. Integer/quarter Asian totals, handicaps, corners, cards, player props and first-half markets are excluded until their settlement and probability distributions are implemented.

The X3 optimizer requires three distinct events, one bookmaker across all three legs, odds within ±5% of the target, at least two independent bookmaker brands per market, quote capture within 15 minutes, model-versus-market edge > 0, and expected value > 0. It never forces a third event.

## Validation limitations

All football probabilities currently carry `EXPLORATORY_NOT_VALIDATED`. The backtest reports walk-forward diagnostic metrics for 1X2, BTTS and Over/Under 2.5 versus a simple competition-frequency baseline. The imported result archive does not provide complete point-in-time publication timestamps, so this diagnostic does not approve market calibration. Joint X3 probability is the product of the three marginal estimates and assumes approximate independence; it is not a correlated joint-score simulation.

No outcome is guaranteed.
