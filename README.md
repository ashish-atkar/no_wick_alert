# No-Wick Candle Telegram Alerts

A local Windows Python monitor for completed Delta Exchange India perpetual-futures candles. It sends a Telegram alert when either exact OHLC condition is true:

- **No upper wick:** `high == open`
- **No lower wick:** `low == close`

If both conditions are true, one alert reports both. This is an alert-only project; it does not place trades.

## Markets and timeframes

Default contracts: `BTCUSD` and `ETHUSD` (Delta Exchange India API symbols; TradingView's `.P` suffix is not used in API requests).

The only supported timeframes are `15m`, `30m`, `1h`, and `4h`.

## Exact same-opening-time comparison

When a higher-timeframe candle triggers an alert, the program checks **only the smaller-timeframe candle whose opening timestamp exactly equals the higher-timeframe candle's opening timestamp**. It reads the OHLC values from each smaller timeframe's own candle data.

Example: if a 4H candle opens at 12:00 IST, the comparison is:

| Interval | Candle checked |
|---|---|
| 4H | 12:00–16:00 |
| 1H | 12:00–13:00 |
| 30m | 12:00–12:30 |
| 15m | 12:00–12:15 |

It does **not** scan all candles inside the 4H period, count internal candles, or substitute later candles such as 12:15 or 12:30. Timestamp equality is required. If the exact matching candle is unavailable from the API, the alert says so instead of choosing a different candle.

Comparison hierarchy:

- 4H alert → 1H, 30m and 15m
- 1H alert → 30m and 15m
- 30m alert → 15m
- 15m alert → no smaller interval comparison

The smaller interval's status reports its own no-wick condition(s), or `Has wick(s) — neither condition met`. Alert timestamps are displayed in IST.

## Run free in the cloud (GitHub Actions) — recommended

A GitHub Actions job runs for about 5.3 hours, checking for new closed candles every minute and sending Telegram alerts. Before it ends, it starts the next run itself, so monitoring is continuous. (GitHub throttles frequent `cron` schedules, so a `*/5` schedule does not work reliably.) An hourly cron is kept as a backup restart. State is kept on a `state` branch so nothing is duplicated or lost between runs (missed candles are caught up automatically). You will see one long-running workflow run in the *Actions* tab, not one run every 5 minutes.

1. Fill in `.env` (Telegram token + chat ID, see below).
2. Run in PowerShell from this folder: `.\deploy.ps1`
   - Installs GitHub CLI if needed, opens a browser **once** for GitHub login, creates a **public** repo (public = unlimited free Actions minutes; your token is stored as an encrypted secret, never committed — `.env` is git-ignored), uploads the secrets and starts the workflow.
3. You will get a Telegram test message, then alerts for each newly closed no-wick candle.

Notes:
- Optional settings (`SYMBOLS`, `TIMEFRAMES`, `DELTA_API_BASE`) are copied from `.env` to repository variables; change them later under *Settings → Secrets and variables → Actions → Variables*.
- Alerts arrive within about a minute of candle close.
- Scheduled workflows are disabled after 60 days without repo activity; the monitor's own state commits count as activity, but if it ever stops, re-enable it in the *Actions* tab.
- If Delta's API rejects GitHub's US-based IPs, the Actions log will show HTTP 403/451 errors; in that case use an always-free VM in an India/Asia region instead.
- Do not run the local monitor and the cloud one at the same time (you'd get duplicate alerts).
- Test locally without the loop: `python main.py --once`; send a test message: `python main.py --test`.

## 1. Install Python (only for local use)

Install Python 3.10 or newer on Windows and enable **Add Python to PATH**. Verify in Command Prompt:

```bat
python --version
```

## 2. Create a Telegram bot

1. In Telegram, open `@BotFather` and send `/newbot`.
2. Follow the prompts and copy the bot token. Keep it private.
3. Open your new bot's chat and press **Start** or send `/start`.
4. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser, replacing `<TOKEN>` with your token.
5. Find `message` → `chat` → `id`. This is your chat ID.

If the result is empty, send `/start` to the bot again and refresh. Never share the token or a URL containing it.

## 3. Set up the project

Extract the ZIP to a folder such as `C:\Trading\no_wick_project_final`. Open Command Prompt in that folder and run:

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
```

Open `.env` in Notepad and replace the Telegram placeholders with your token and chat ID. Example:

```ini
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
SYMBOLS=BTCUSD,ETHUSD
TIMEFRAMES=15m,30m,1h,4h
DELTA_API_BASE=https://api.india.delta.exchange
POLL_DELAY_SECONDS=2
```

Do not add quotes around values and do not share `.env`.

## 4. Run the monitor

```bat
.venv\Scripts\activate
python main.py
```

Alternatively, double-click `run_monitor.bat` after setup. Keep the laptop awake, connected to the internet, and the terminal running. Press `Ctrl+C` to stop.

On first launch, the app stores the latest completed candle for each contract/timeframe as a baseline and skips old alerts. It then monitors newly completed candles.

## 5. Test Telegram delivery

You can test the bot using this URL after replacing the placeholders:

`https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<CHAT_ID>&text=Test%20message%20from%20no-wick%20monitor`

A successful response contains `"ok": true`. Keep the token private.

## Project files

- `main.py` — candle polling, closed-candle validation, exact timestamp matching and Telegram notifications.
- `.env.example` — configuration template.
- `.env` — your private credentials; create this locally.
- `requirements.txt` — Python dependencies.
- `deploy.ps1` — one-command cloud deploy to GitHub Actions.
- `.github/workflows/monitor.yml` — scheduled cloud monitor.
- `run_monitor.bat` — Windows launcher.
- `state.json` — generated automatically to prevent duplicate alerts.
- `tests/test_logic.py` — offline logic tests.

## Notes

- Only completed candles trigger alerts.
- OHLC values are compared as decimals without rounding.
- The same-start comparison uses each timeframe's own OHLC values.
- State is saved after processing to prevent duplicate alerts after restarts.
- If comparison retrieval or Telegram delivery fails, the candle is not marked processed and is retried.
- The app uses REST polling around candle boundaries and waits briefly for the exchange to publish final values.
- Confirm that the TradingView chart is on Delta Exchange India and uses the same price source. Different exchanges or price types can have different highs and lows.

This tool is for technical monitoring only and is not investment advice.
