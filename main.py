import os, hmac, json, hashlib
from urllib.parse import parse_qsl
from pathlib import Path
from contextlib import asynccontextmanager
import psycopg
from psycopg.rows import dict_row
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton, Update
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BOT_TOKEN=os.getenv("BOT_TOKEN","")
WEBAPP_URL=(os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL","")).rstrip("/")
WEBHOOK_SECRET=os.getenv("WEBHOOK_SECRET","")
DATABASE_URL=os.getenv("DATABASE_URL","")
BASE_DIR=Path(__file__).parent
bot=Bot(BOT_TOKEN) if BOT_TOKEN else None
dp=Dispatcher()

def db():
    if not DATABASE_URL: raise HTTPException(503,"Database is not configured")
    return psycopg.connect(DATABASE_URL,row_factory=dict_row,connect_timeout=8)

def verify_init_data(init_data):
    if not BOT_TOKEN or not init_data: raise HTTPException(401,"Open BelPDD inside Telegram")
    values=dict(parse_qsl(init_data,keep_blank_values=True))
    received=values.pop("hash",None)
    if not received: raise HTTPException(401,"Invalid Telegram authorization")
    check="\\n".join(f"{k}={v}" for k,v in sorted(values.items()))
    secret=hmac.new(b"WebAppData",BOT_TOKEN.encode(),hashlib.sha256).digest()
    calculated=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated,received): raise HTTPException(401,"Telegram authorization check failed")
    try:
        user=json.loads(values["user"])
        return int(user["id"]),user
    except (KeyError,ValueError,TypeError,json.JSONDecodeError):
        raise HTTPException(401,"Telegram user is missing")

@dp.message(CommandStart())
async def start(message:Message):
    if not WEBAPP_URL:
        await message.answer("BelPDD запускается. Веб-приложение пока не настроено.")
        return
    keyboard=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🚘 Открыть BelPDD",web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer("🇧🇾 <b>BelPDD — подготовка к экзамену ПДД Беларуси</b>\\n\\nВыбирай тему, решай учебные билеты и разбирай ошибки. Прогресс сохраняется в личном профиле.",reply_markup=keyboard,parse_mode="HTML")

@asynccontextmanager
async def lifespan(app:FastAPI):
    if bot and WEBAPP_URL and WEBHOOK_SECRET:
        await bot.set_webhook(f"{WEBAPP_URL}/telegram/webhook",secret_token=WEBHOOK_SECRET,allowed_updates=dp.resolve_used_update_types())
    yield
    if bot: await bot.session.close()

app=FastAPI(title="BelPDD",lifespan=lifespan)
app.mount("/static",StaticFiles(directory=BASE_DIR/"static"),name="static")

@app.get("/")
async def index(): return FileResponse(BASE_DIR/"static"/"index.html")

@app.post("/api/answer")
async def save_answer(request:Request):
    payload=await request.json()
    user_id,user=verify_init_data(request.headers.get("X-Telegram-Init-Data",""))
    try:
        qid=int(payload["question_id"]); selected=int(payload["selected_answer"]); correct=int(payload["correct_answer"])
        topic=str(payload["topic"])[:40]; mode=str(payload.get("mode","practice"))[:40]; ok=selected==correct
        with db() as conn:
            conn.execute("""INSERT INTO belpdd_users(telegram_id,username,first_name,last_name,last_seen_at)
                VALUES(%s,%s,%s,%s,NOW()) ON CONFLICT(telegram_id) DO UPDATE SET username=EXCLUDED.username,
                first_name=EXCLUDED.first_name,last_name=EXCLUDED.last_name,last_seen_at=NOW()""",
                (user_id,user.get("username"),user.get("first_name"),user.get("last_name")))
            conn.execute("""INSERT INTO belpdd_attempts(telegram_id,question_id,topic,selected_answer,correct_answer,is_correct,mode)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",(user_id,qid,topic,selected,correct,ok,mode))
            conn.execute("""INSERT INTO belpdd_topic_progress(telegram_id,topic,answered,correct,updated_at)
                VALUES(%s,%s,1,%s,NOW()) ON CONFLICT(telegram_id,topic) DO UPDATE SET
                answered=belpdd_topic_progress.answered+1,correct=belpdd_topic_progress.correct+EXCLUDED.correct,updated_at=NOW()""",
                (user_id,topic,1 if ok else 0))
        return {"ok":True,"saved":True,"is_correct":ok}
    except (KeyError,TypeError,ValueError): raise HTTPException(400,"Invalid answer payload")

@app.get("/api/progress")
async def get_progress(request:Request):
    user_id,_=verify_init_data(request.headers.get("X-Telegram-Init-Data",""))
    with db() as conn:
        totals=conn.execute("""SELECT COUNT(*) AS answered,COUNT(*) FILTER(WHERE is_correct) AS correct,
            COUNT(*) FILTER(WHERE NOT is_correct) AS mistakes FROM belpdd_attempts WHERE telegram_id=%s""",(user_id,)).fetchone()
        topics=conn.execute("SELECT topic,answered,correct FROM belpdd_topic_progress WHERE telegram_id=%s ORDER BY topic",(user_id,)).fetchall()
        mistakes=conn.execute("""SELECT DISTINCT ON(question_id) question_id,topic,created_at FROM belpdd_attempts
            WHERE telegram_id=%s AND NOT is_correct ORDER BY question_id,created_at DESC""",(user_id,)).fetchall()
    return {"ok":True,"totals":totals,"topics":topics,"mistakes":mistakes}

@app.post("/telegram/webhook")
async def telegram_webhook(request:Request):
    if not bot: raise HTTPException(503,"BOT_TOKEN is not configured")
    if WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token","")!=WEBHOOK_SECRET:
        raise HTTPException(403,"Invalid webhook secret")
    update=Update.model_validate(await request.json(),context={"bot":bot})
    await dp.feed_update(bot,update)
    return {"ok":True}

@app.get("/health")
async def health(): return {"ok":True,"service":"BelPDD","database_configured":bool(DATABASE_URL)}
