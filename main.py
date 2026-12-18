import asyncio
import csv
import io
import os
import sqlite3
import urllib.request
from datetime import datetime

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InputMediaPhoto
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder

# ================= НАСТРОЙКИ =================
BOT_TOKEN = "9268226910:AAHGnPP4zMwwXb-VeiT0VleUB7RiuRfqlPI"
ADMIN_ID = 8883984123  # <-- ОБЯЗАТЕЛЬНО замени на свой ID из @userinfobot

SHEET_ID = "1M7P_LsF6M15V_7LIIn_2wkQMF2AAUbAvsobs_o9V9xU"
SHEET_GID = "0"
# =============================================

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Временное хранилище для сбора 10 фото админом
collecting = {}

# === БАЗА ЗАКАЗОВ ===
conn = sqlite3.connect("shop.db", check_same_thread=False)
cur = conn.cursor()
cur.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    product_name TEXT,
    price INTEGER,
    created_at TEXT
)
""")
conn.commit()


# === ЧТЕНИЕ ТОВАРОВ ИЗ GOOGLE ТАБЛИЦЫ ===
def fetch_products():
    url = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/gviz/tq?tqx=out:csv&gid={SHEET_GID}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept": "text/csv,application/csv,*/*"
    })
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8-sig")

    rows = list(csv.reader(io.StringIO(raw)))
    if len(rows) < 2:
        return []

    products = []
    for row in rows[1:]:
        if len(row) < 6:
            continue

        p_id = (row[0] or "").strip()
        name = (row[1] or "").strip()
        desc = (row[2] or "").strip()
        price_raw = (row[3] or "0").strip().replace(" ", "").replace("₽", "")
        size = (row[4] or "").strip()
        stock_raw = (row[5] or "0").strip()
        photos_raw = (row[6] if len(row) > 6 else "").strip()
        status = (row[7] if len(row) > 7 else "").strip().lower()

        if not name:
            continue

        try:
            stock = int(float(stock_raw))
        except ValueError:
            stock = 0
        if stock <= 0:
            continue

        if status and status not in ("в наличии", "наличие", "есть"):
            continue

        try:
            price = int(float(price_raw))
        except ValueError:
            price = 0

        # Разделяем 10 фото по запятой или переносу строки
        photos = [p.strip() for p in photos_raw.replace("|", ",").replace("\n", ",").split(",") if p.strip()]
        if not p_id:
            p_id = str(len(products) + 1)

        products.append({
            "id": p_id,
            "name": name,
            "description": desc,
            "price": price,
            "size": size,
            "stock": stock,
            "photos": photos,
        })
    return products


# === КЛАВИАТУРА ===
def main_menu():
    kb = ReplyKeyboardBuilder()
    kb.button(text="🛍 Каталог товаров")
    kb.button(text="🛒 Заказать")
    kb.button(text="📦 Мои заказы")
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)


@dp.message(Command("start"))
async def start(message: Message):
    await message.answer(
        "Привет! Добро пожаловать в Pereshivaldo Ship 🛍\n\nВыбери действие:",
        reply_markup=main_menu()
    )


# === КАТАЛОГ (ОТПРАВЛЯЕТ ДО 10 ФОТО АЛЬБОМОМ) ===
@dp.message(F.text == "🛍 Каталог товаров")
async def catalog(message: Message):
    try:
        products = fetch_products()
    except Exception as e:
        await message.answer(f"Ошибка чтения таблицы: {e}")
        return

    if not products:
        await message.answer("Пока нет товаров в наличии 😔")
        return

    for p in products:
        caption = f"<b>{p['name']}</b>\n\n{p['description']}"
        if p["size"]:
            caption += f"\n\nРазмер: {p['size']}"
        caption += f"\n💰 Цена: {p['price']} ₽\nОстаток: {p['stock']}"

        photos = p["photos"][:10]  # максимум 10 фото в альбоме Telegram

        if len(photos) > 1:
            # Отправляем альбомом
            media = [
                InputMediaPhoto(
                    media=ph,
                    caption=caption if i == 0 else None,
                    parse_mode="HTML" if i == 0 else None
                )
                for i, ph in enumerate(photos)
            ]
            try:
                await bot.send_media_group(chat_id=message.chat.id, media=media)
                await asyncio.sleep(1)
                continue
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                try:
                    await bot.send_media_group(chat_id=message.chat.id, media=media)
                    await asyncio.sleep(1)
                    continue
                except Exception:
                    pass
            except Exception:
                pass  # если альбом не ушёл — отправим по одному ниже

        # Если 1 фото или альбом не сработал — шлём по одному
        sent = False
        for ph in photos:
            try:
                await bot.send_photo(message.chat.id, ph, caption=caption, parse_mode="HTML")
                sent = True
                await asyncio.sleep(1)
                break
            except Exception:
                continue

        if not sent:
            await message.answer(caption, parse_mode="HTML")
            await asyncio.sleep(0.5)


# === ЗАКАЗАТЬ ===
@dp.message(F.text == "🛒 Заказать")
async def order_menu(message: Message):
    try:
        products = fetch_products()
    except Exception as e:
        await message.answer(f"Ошибка чтения таблицы: {e}")
        return

    if not products:
        await message.answer("Нет товаров для заказа.")
        return

    kb = InlineKeyboardBuilder()
    for p in products:
        kb.button(text=f"{p['name']} — {p['price']} ₽", callback_data=f"order:{p['id']}")
    kb.adjust(1)

    await message.answer("Выбери товар:", reply_markup=kb.as_markup())


@dp.callback_query(F.data.startswith("order:"))
async def process_order(call: CallbackQuery):
    p_id = call.data.split(":")[1]
    try:
        products = fetch_products()
    except Exception:
        await call.answer("Ошибка загрузки товаров", show_alert=True)
        return

    product = next((p for p in products if str(p["id"]) == str(p_id)), None)
    if not product:
        await call.answer("Товар не найден или закончился", show_alert=True)
        return

    username = call.from_user.username or "без_ника"
    now = datetime.now().strftime("%d.%m.%Y %H:%M")

    cur.execute(
        "INSERT INTO orders (user_id, username, product_name, price, created_at) VALUES (?, ?, ?, ?, ?)",
        (call.from_user.id, username, product["name"], product["price"], now)
    )
    conn.commit()

    try:
        await bot.send_message(
            ADMIN_ID,
            f"🔔 <b>Новый заказ!</b>\n\n"
            f"Товар: {product['name']}\nЦена: {product['price']} ₽\n"
            f"Покупатель: @{username} (ID: {call.from_user.id})\nВремя: {now}",
            parse_mode="HTML"
        )
    except Exception:
        pass

    await call.message.edit_text(
        f"✅ <b>Заявка оформлена!</b>\n\n"
        f"Товар: {product['name']}\nЦена: {product['price']} ₽\n"
        f"Для связи и оплаты: @fomik7\nДата: {now}",
        parse_mode="HTML"
    )
    await call.answer("Готово!")


# === МОИ ЗАКАЗЫ ===
@dp.message(F.text == "📦 Мои заказы")
async def my_orders(message: Message):
    cur.execute(
        "SELECT product_name, price, created_at FROM orders WHERE user_id = ? ORDER BY id DESC",
        (message.from_user.id,)
    )
    orders = cur.fetchall()

    if not orders:
        await message.answer("У тебя пока нет заказов.")
        return

    text = "📦 <b>Твои заказы:</b>\n\n"
    for name, price, created_at in orders:
        text += f"• {name} — {price} ₽ ({created_at})\n"
    await message.answer(text, parse_mode="HTML")


# === СБОР FILE_ID ДЛЯ АЛЬБОМА (ДЛЯ АДМИНА) ===
@dp.message(Command("collect"))
async def collect_start(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    collecting[message.from_user.id] = []
    await message.answer("📸 Отправь нужные фото (до 10 шт). Когда закончишь — напиши /done")


@dp.message(Command("done"))
async def collect_done(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    photos = collecting.pop(message.from_user.id, [])
    if not photos:
        await message.answer("Ты ещё не отправил ни одного фото.")
        return
    joined = ",".join(photos)
    await message.answer(
        f"Готово! Скопируй эту строку и вставь в ячейку <b>G</b> в таблице:\n\n<code>{joined}</code>",
        parse_mode="HTML"
    )


@dp.message(F.photo)
async def collect_photo(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    if message.from_user.id in collecting:
        collecting[message.from_user.id].append(message.photo[-1].file_id)
        count = len(collecting[message.from_user.id])
        await message.answer(f"Добавлено фото ({count}/10). Ещё или /done")
    else:
        file_id = message.photo[-1].file_id
        await message.answer(
            f"Одиночный код (вставь в столбец G):\n<code>{file_id}</code>\n\n"
            f"Чтобы собрать сразу 10 фото — напиши /collect",
            parse_mode="HTML"
        )


# === ВЕБ-СЕРВЕР ДЛЯ RENDER ===
async def handle(request):
    return web.Response(text="Bot is running")


async def start_web():
    app = web.Application()
    app.router.add_get("/", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def main():
    asyncio.create_task(start_web())
    print("Бот запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())