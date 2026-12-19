# Nifty 50 Stock Market Strategy Terminal

TradingView-style web terminal and scanner for all 50 NIFTY 50 stocks + 10 NSE sector indices.

## Strategy
- **Phase 1 (Potential Setups)**:
  - Previous Market Structure (`Prev MS`) breakout + move away (>= 0.5%) + pullback/retest.
  - Price above all 3 EMAs (`10`, `20`, `50`) for Bullish; below all 3 EMAs for Bearish.
- **Phase 2 (Entry Signals)**:
  - Detects **Engulfing Candle**, **Pinbar**, and **Inside Bar Break** at `Prev MS`.
  - Calculates Entry, Stop Loss, and 1:2 Target.
- **Indicators & UI**:
  - EMA 10, 20, 50 overlay and synced **ADX (14, 14)** sub-pane with horizontal line at `20`.
  - Separate Watchlist sections: `INTERESTED`, `ENTRY SIGNALS`, `ADX > 20`, `ADX > 18`, `SCANNED`, plus **Sector-grouped `All` tab** with each Sector Index on top.
  - Full drawing toolbar (Trendline, H-Line, Rectangle, Long/Short Position, Path, Text, Magnet Snap, Undo/Clear) and customizable candle colors.

## Run Locally
```bash
python stock_terminal_server.py
```
Open `http://127.0.0.1:8766`.

## Deploy on Render
This repo includes `render.yaml` and reads the `PORT` environment variable automatically (binding to `0.0.0.0` on Render).
1. Push this repo to GitHub.
2. In Render, click **New → Blueprint** (or **New → Web Service**) and connect this GitHub repo.
3. Render automatically runs `python stock_terminal_server.py`.
