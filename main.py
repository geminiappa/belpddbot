import os
import secrets
from pathlib import Path
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton, Update
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = (os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
BASE_DIR = Path(__file__).parent
bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()

@dp.message(CommandStart())
async def start(message: Message):
    if not WEBAPP_URL:
        await message.answer("BelPDD запускается. Веб-приложение пока не настроено.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🚘 Открыть BelPDD", web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer(
        "🇧🇾 <b>BelPDD — подготовка к экзамену ПДД Беларуси</b>\n\n"
        "Изучай темы, решай карточки, проходи пробные билеты и разбирай ошибки. "
        "Прогресс сохраняется в приложении на этом устройстве.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )

@asynccontextmanager
async def lifespan(app: FastAPI):
    if bot and WEBAPP_URL and WEBHOOK_SECRET:
        await bot.set_webhook(
            f"{WEBAPP_URL}/telegram/webhook",
            secret_token=WEBHOOK_SECRET,
            allowed_updates=dp.resolve_used_update_types()
        )
    yield
    if bot:
        await bot.session.close()

app = FastAPI(title="BelPDD", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")

@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if not bot:
        raise HTTPException(503, "BOT_TOKEN is not configured")
    if WEBHOOK_SECRET and not secrets.compare_digest(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), WEBHOOK_SECRET
    ):
        raise HTTPException(403, "Invalid webhook secret")
    update = Update.model_validate(await request.json(), context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}

@app.get("/health")
async def health():
    return {"ok": True, "service": "BelPDD"}
