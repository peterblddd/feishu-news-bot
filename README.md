# 📰 Feishu Hourly News Bot

Fetches top crypto news from [6551.io](https://ai.6551.io) every hour and posts a rich-text summary to a Feishu group via webhook.

## Features

- 🔄 Runs every hour via macOS LaunchAgent
- 🧠 AI-scored news filtering (score ≥ 80)
- 🔍 Fuzzy deduplication across sources (SequenceMatcher ≥ 45%)
- 📊 Rich Feishu card with signal indicators (🟢 long / 🔴 short / ⚪ neutral)
- ♻️ Retry with exponential backoff on API failures

## Quick Start

### 1. Clone & install dependencies

```bash
git clone https://github.com/YOUR_USERNAME/feishu-news-bot.git
cd feishu-news-bot
pip3 install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your actual tokens
```

| Variable | Description |
|---|---|
| `OPENNEWS_TOKEN` | JWT token from [6551.io](https://ai.6551.io) |
| `FEISHU_WEBHOOK_URL` | Feishu group bot webhook URL |

### 3. Run

```bash
# Single run
python3 news_bot.py

# Continuous (every hour)
python3 news_bot.py --loop
```

### 4. (Optional) macOS LaunchAgent — auto-run every hour

```bash
# Edit the plist to set your webhook URL and script path
cp io.antigravity.feishu-news-bot.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/io.antigravity.feishu-news-bot.plist
```

Check logs:
```bash
tail -f /tmp/feishu-news-bot.log
```

## Configuration

Edit these constants in `news_bot.py` to customize behavior:

| Constant | Default | Description |
|---|---|---|
| `TOP_N` | 8 | Number of articles per digest |
| `MIN_SCORE` | 80 | Minimum AI score threshold |
| `INTERVAL_SECONDS` | 3600 | Loop interval (seconds) |
| `SIMILARITY_THRESHOLD` | 0.45 | Dedup sensitivity (0-1) |

## License

MIT
