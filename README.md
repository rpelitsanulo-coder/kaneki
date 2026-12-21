# KANEKI Casino

Telegram bot + Mini App hosted on Railway.

## Railway variables
- `BOT_TOKEN` — Telegram bot token (the only secret you need to enter).
- `APP_URL` — public Railway domain; set automatically after domain creation.

The bot uses the existing owner IDs embedded in the supplied Mini App source.

## Important note about game data
The supplied `KANEKI-Offline 2.html` app stores its game state in the browser's `localStorage`. This deployment serves that original interface without changing its game mechanics, but balances and inventory are currently browser/device-local, not synchronized to a central database. Do not treat the offline demo balance as a real payment balance. Server-side account persistence and payment verification require a separate backend integration.

## Local run
```bash
pip install -r requirements.txt
BOT_TOKEN=... APP_URL=https://your-domain.up.railway.app uvicorn app:app --host 0.0.0.0 --port 8000
```
