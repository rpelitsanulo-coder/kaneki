import asyncio
import logging
import os
import random
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, MenuButtonWebApp, Message, ReplyKeyboardMarkup,
    WebAppInfo,
)
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kaneki")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
APP_URL = os.getenv("APP_URL", "").strip().rstrip("/")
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
    rows = [[KeyboardButton(text="🎮 Открыть казино")],
            [KeyboardButton(text="Позвать Даньку")]]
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

@dp.message(F.text == "Позвать Даньку")
async def call_danka(message: Message):
    user = message.from_user
    label = f"@{user.username}" if user and user.username else (user.full_name if user else "Пользователь")
    for owner_id in OWNER_IDS:
        try:
            await bot.send_message(owner_id, f"🔔 Позвали Даньку: {label} (ID {user.id if user else '—'})")
        except Exception:
            log.info("Could not notify owner %s", owner_id)
    await message.answer("Позвал. Жди ответа.")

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

@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot, polling_task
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

app = FastAPI(title="KANEKI Casino", lifespan=lifespan)

@app.get("/health")
async def health():
    return {"status": "ok", "bot_configured": bool(BOT_TOKEN), "webapp_configured": bool(APP_URL)}

@app.get("/")
async def index():
    return FileResponse(Path(__file__).with_name("index.html"))

@app.get("/favicon.ico")
async def favicon():
    return JSONResponse({}, status_code=204)
