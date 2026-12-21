import asyncio
import hashlib
import hmac
import json
import logging
import os
import random
import time
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, MenuButtonWebApp, Message, ReplyKeyboardMarkup,
    WebAppInfo,
)
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kaneki")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
APP_URL = (os.getenv("APP_URL", "").strip().rstrip("/") or (f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN', '').strip()}" if os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip() else ""))
OWNER_IDS = [8526756128, 5982037496]

dp = Dispatcher()
bot = None
polling_task = None

SHORT_REPLIES = [
    "Я здесь. Что дальше?",
    "Канеки слушает.",
    "Понял тебя.",
    "Интересный ход.",
    "Попробуй ещё раз.",
    "Игра начинается.",
    "Не сдавайся.",
]
assert all(len(reply) <= 50 for reply in SHORT_REPLIES)

def main_keyboard():
    rows = [[KeyboardButton(text="🎮 Открыть казино")]]
    if APP_URL:
        rows[0][0].web_app = WebAppInfo(url=APP_URL)
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def app_inline_keyboard():
    if not APP_URL:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎮 Открыть KANEKI", web_app=WebAppInfo(url=APP_URL))
    ]])

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Добро пожаловать в KANEKI. Выбирай игру.",
        reply_markup=main_keyboard(),
    )
    markup = app_inline_keyboard()
    if markup:
        await message.answer("Открывай казино:", reply_markup=markup)

@dp.message(Command("app"))
async def open_app(message: Message):
    markup = app_inline_keyboard()
    if markup:
        await message.answer("Запускай KANEKI:", reply_markup=markup)
    else:
        await message.answer("Мини-приложение ещё настраивается.")

@dp.message(F.text == "🎮 Открыть казино")
async def open_app_button(message: Message):
    markup = app_inline_keyboard()
    if markup:
        await message.answer("Нажми, чтобы открыть казино:", reply_markup=markup)
    else:
        await message.answer("Мини-приложение ещё настраивается.")

@dp.message()
async def short_reply(message: Message):
    if message.chat.type == "private":
        await message.reply(random.choice(SHORT_REPLIES), reply_markup=main_keyboard())
        return
    # In groups, speak only when this message is a reply to another human.
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.is_bot:
            return
        await message.reply(random.choice(SHORT_REPLIES))

def telegram_user_id(init_data: str) -> int:
    if not BOT_TOKEN or not init_data:
        raise HTTPException(status_code=401, detail="Telegram session required")
    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received_hash = data.pop("hash", "")
        if not received_hash:
            raise ValueError("missing hash")
        check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            raise ValueError("invalid signature")
        auth_date = int(data.get("auth_date", "0"))
        now = int(time.time())
        if auth_date > now + 60 or now - auth_date > 86400:
            raise ValueError("expired Telegram session")
        user = json.loads(data["user"])
        return int(user["id"])
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Rejected Telegram Mini App session: %s", exc)
        raise HTTPException(status_code=401, detail="Invalid or expired Telegram session") from exc


@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot, polling_task
    app.state.db_pool = None
    if DATABASE_URL:
        try:
            import asyncpg
            app.state.db_pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
            async with app.state.db_pool.acquire() as conn:
                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS kaneki_game_state (
                        telegram_user_id BIGINT PRIMARY KEY,
                        state JSONB NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS kaneki_settings (
                        setting_key TEXT PRIMARY KEY,
                        setting_value TEXT NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)
            log.info("KANEKI PostgreSQL state storage ready")
        except Exception:
            log.exception("PostgreSQL connection failed; local browser storage remains available")
    if BOT_TOKEN:
        bot = Bot(BOT_TOKEN)
        try:
            await bot.set_my_commands([
                BotCommand(command="start", description="Запустить KANEKI"),
                BotCommand(command="app", description="Открыть казино"),
            ])
            if APP_URL:
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="Открыть казино", web_app=WebAppInfo(url=APP_URL))
                )
            polling_task = asyncio.create_task(dp.start_polling(bot))
            log.info("Telegram bot polling started")
        except Exception:
            log.exception("Telegram bot startup failed")
    else:
        log.warning("BOT_TOKEN is not set; website is online, bot polling is disabled")
    yield
    if polling_task:
        polling_task.cancel()
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
    if bot:
        await bot.session.close()
    if app.state.db_pool:
        await app.state.db_pool.close()

app = FastAPI(title="KANEKI Casino", lifespan=lifespan)

@app.get("/api/state")
async def get_game_state(request: Request, x_telegram_init_data: str = Header(default="")):
    user_id = telegram_user_id(x_telegram_init_data)
    pool = request.app.state.db_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is not connected")
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT state FROM kaneki_game_state WHERE telegram_user_id = $1", user_id)
    return {"state": json.loads(row["state"]) if row else None}


@app.post("/api/state")
async def save_game_state(request: Request, x_telegram_init_data: str = Header(default="")):
    user_id = telegram_user_id(x_telegram_init_data)
    pool = request.app.state.db_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is not connected")
    try:
        payload = await request.json()
        state = payload.get("state") if isinstance(payload, dict) else None
        if not isinstance(state, dict):
            raise ValueError("state must be an object")
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        if len(encoded) > 1_000_000:
            raise ValueError("state is too large")
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid game state") from exc
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO kaneki_game_state (telegram_user_id, state, updated_at)
            VALUES ($1, $2::jsonb, NOW())
            ON CONFLICT (telegram_user_id)
            DO UPDATE SET state = EXCLUDED.state, updated_at = NOW()
        """, user_id, encoded)
    return {"ok": True}



def require_owner(init_data: str) -> int:
    user_id = telegram_user_id(init_data)
    if user_id not in OWNER_IDS:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user_id


@app.get("/api/admin/ton-wallet")
async def get_admin_ton_address(request: Request, x_telegram_init_data: str = Header(default="")):
    require_owner(x_telegram_init_data)
    pool = request.app.state.db_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is not connected")
    async with pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT setting_value FROM kaneki_settings WHERE setting_key = 'public_ton_address'"
        )
    return {"address": value or ""}


@app.post("/api/admin/ton-wallet")
async def save_admin_ton_address(request: Request, x_telegram_init_data: str = Header(default="")):
    require_owner(x_telegram_init_data)
    pool = request.app.state.db_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="Database is not connected")
    try:
        payload = await request.json()
        address = str(payload.get("address", "")).strip()
        import re
        if not re.fullmatch(r"(?:[EU]Q[A-Za-z0-9_-]{46}|0:[0-9a-fA-F]{64})", address):
            raise ValueError("invalid TON address")
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Enter a valid public TON address") from exc
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO kaneki_settings (setting_key, setting_value, updated_at)
            VALUES ('public_ton_address', $1, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
        """, address)
    return {"ok": True, "address": address}


@app.get("/health")
async def health():
    return {"status": "ok", "bot_configured": bool(BOT_TOKEN), "webapp_configured": bool(APP_URL)}

@app.get("/kaneki-theme.css")
async def kaneki_theme():
    return FileResponse(Path(__file__).with_name("kaneki-theme.css"), media_type="text/css")

@app.get("/")
async def index():
    html = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
    html = html.replace("</head>", '<link rel="stylesheet" href="/kaneki-theme.css?v=20261221-rubup"></head>')

    bonus_hub = """
    <section class="bonus-hub" aria-label="Бонусы KANEKI">
      <div class="bonus-head"><div><span class="bonus-kicker">KANEKI REWARDS</span><h2>Бонусы и подарки</h2></div><span class="bonus-mark">✦</span></div>
      <div class="bonus-grid">
        <button class="bonus-card bonus-daily" data-go="cases" type="button">
          <span class="bonus-icon"><svg viewBox="0 0 48 48" aria-hidden="true"><path d="M8 20h32v21H8zM5 14h38v8H5zM24 14v27M24 14c-9 0-13-2-13-6 0-3 3-4 6-2 3 2 7 8 7 8Zm0 0c9 0 13-2 13-6 0-3-3-4-6-2-3 2-7 8-7 8Z" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
          <span class="bonus-tag">КАЖДЫЙ ДЕНЬ</span><b>Подарок дня</b><small>Открой бесплатный кейс</small><span class="bonus-link">Забрать <i>↗</i></span>
        </button>
        <button class="bonus-card bonus-topup" id="bonusTopup" type="button">
          <span class="bonus-icon"><svg viewBox="0 0 48 48" aria-hidden="true"><path d="M8 13h32v26H8zM8 19h32M15 8h18M17 27h14M24 22v10m-5-5h10" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></span>
          <span class="bonus-tag">БОНУС К ДЕПОЗИТУ</span><b>Больше звёзд</b><small>Бонус зависит от суммы</small><span class="bonus-link">Пополнить <i>↗</i></span>
        </button>
        <button class="bonus-card bonus-inventory" data-go="prof" type="button">
          <span class="bonus-icon"><svg viewBox="0 0 48 48" aria-hidden="true"><path d="M24 5 29 17l13 1-10 9 3 13-11-7-11 7 3-13-10-9 13-1z" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/></svg></span>
          <span class="bonus-tag">ТВОИ НАГРАДЫ</span><b>Коллекция</b><small>Все подарки в одном месте</small><span class="bonus-link">Открыть <i>↗</i></span>
        </button>
      </div>
    </section>
    """;
    html = html.replace('<div class="games">', bonus_hub + '\n    <div class="games">');
    html = html.replace('ПОСЛЕДНИЕ ВЫИГРЫШИ', 'ПОСЛЕДНИЕ РАУНДЫ');
    html = html.replace('<span>LIVE</span>', '<span>DEMO</span>');
    html = html.replace('</body>', '<script>document.addEventListener("click",function(e){if(e.target.closest("#bonusTopup")){var b=document.getElementById("topupBtn");if(b)b.click();}});</script></body>');
    return HTMLResponse(html)

@app.get("/favicon.ico")
async def favicon():
    return JSONResponse({}, status_code=204)
