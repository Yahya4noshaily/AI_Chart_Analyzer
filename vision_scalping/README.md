# Quantum Pro Max 2

The signal is a snapshot estimate of direction over the next three bars. The interface displays شراء or بيع. Successful API responses contain only the analysis field with BUY or SELL. Invalid files, identifiable symbol/timeframe mismatches and provider failures return a separate error.

Run the app with `uvicorn app:app` from this directory after installing requirements.txt. Run the regression tests with `python -m unittest test_scalping` in an environment with the FastAPI TestClient dependencies.

Use POST /analyze with the chart, market, tf and mode form fields. For M1+M5 supply context as the second chart. Images use a user-supplied OpenAI API key and a single structured observation request. The image model reads closed candles and cannot choose the displayed direction directly. The Shortcuts JSON endpoint /shortcut/analyze accepts the same market, tf and mode fields, the API key, and a single base64 image in chart. No order execution or broker credentials are used.

CSV input uses comma-separated UTF-8 rows with time, open, high, low, close. It also accepts timestamp or datetime as the time column and an optional symbol column. Timestamps are UTC ISO strings, Unix seconds or Unix milliseconds. Provide at least 25 consecutive rows at the selected interval. The last row is treated as potentially forming and excluded. For paired files the latest completed M5 candle must be available by the M1 decision time.

## Historical replay

The numerical test uses [Dukascopy XAUUSD bid and ask M1 data archived by Market-Data-Lab](https://github.com/kevingtlin/Market-Data-Lab/tree/9d19afba6e1a1c2f9c4fbe85cb2fcf2778584dc7). Put the six bid and ask CSVs for July, August and September 2026 in one directory. Use the original filenames under xauusd/bid/m1 and xauusd/ask/m1, then run `python research/replay.py DIRECTORY` with NumPy installed.

The model uses signed features without a directional intercept. Coefficients are fit on July. An August validation accepts the fitted coefficients separately for each timeframe only if they improve directional hits and at least preserve mean bid/ask P&L versus the fixed rules. Both profiles are frozen before the September evaluation. Other markets use the fixed rules. The released coefficients and the full results, including the latest-move comparison, are in profiles.json and benchmark.json.

For both timeframes the test uses closed bid candles, a next-open entry, and a third-bar close exit. Longs enter at ask and exit at bid, while shorts enter at bid and exit at ask. The positions do not overlap within a timeframe. Fees, slippage, network latency and live fills are outside this replay. September mean returns after spread were negative. Screenshot extraction and the other markets have no measured performance here.
