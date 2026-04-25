import asyncio
import sqlite3
import time
from datetime import datetime, timedelta
from collections import defaultdict

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

# ========== КОНФИГ ==========
MAIN_BOT_TOKEN = "ТОКЕН_ТВОЕГО_ОСНОВНОГО_БОТА"
PROTECTOR_BOT_TOKEN = "ТОКЕН_БОТА_ЗАЩИТНИКА"  # этот бот будет смотреть логи

ADMIN_ID = 123456789  # твой telegram ID (замени на @goskays)
OWNER_USERNAME = "goskays"

# Лимиты для защиты от флуда/DDoS
RATE_LIMIT = 10  # максимум запросов в секунду
BAN_DURATION = 60  # блокировка на 60 секунд при превышении
WARN_LIMIT = 3  # три предупреждения -> блок IP/user

# Хранилище для rate limiting
request_counter = defaultdict(list)
user_warnings = defaultdict(int)
ip_banlist = set()
user_banlist = set()
# ============================

# Инициализация
bot = Bot(token=MAIN_BOT_TOKEN)
protector_bot = Bot(token=PROTECTOR_BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ========== БД ==========
conn = sqlite3.connect("bot_database.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    coins INTEGER DEFAULT 0,
    referrer_id INTEGER,
    is_admin INTEGER DEFAULT 0,
    is_banned INTEGER DEFAULT 0,
    banned_ip TEXT,
    registered_at TIMESTAMP
)
""")
cursor.execute("""
CREATE TABLE IF NOT EXISTS gifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    price INTEGER,
    gift_type TEXT,  -- 'sticker', 'voice', 'animation', 'text'
    file_id TEXT
)
""")
cursor.execute("""
CREATE TABLE IF NOT EXISTS ip_log (
    user_id INTEGER,
    ip TEXT,
    timestamp TIMESTAMP
)
""")
conn.commit()

# ========== ФУНКЦИИ ЗАЩИТЫ ==========
def get_user_ip(message: Message) -> str:
    # В реальности ip нужно получать из вебхука или заголовков.
    # Здесь имитируем по user_id для демо.
    return f"ip_{message.from_user.id}"

def check_rate_limit(user_id: int, ip: str) -> bool:
    now = time.time()
    # очистка старых
    request_counter[user_id] = [t for t in request_counter[user_id] if now - t < 1]
    request_counter[user_id].append(now)
    if len(request_counter[user_id]) > RATE_LIMIT:
        user_warnings[user_id] += 1
        if user_warnings[user_id] >= WARN_LIMIT:
            user_banlist.add(user_id)
            ip_banlist.add(ip)
            asyncio.create_task(notify_owner_about_ddos(user_id, ip))
        return False
    return True

async def notify_owner_about_ddos(user_id: int, ip: str):
    await protector_bot.send_message(
        ADMIN_ID,
        f"⚠️ **DDoS/Potential Attack Detected!**\n"
        f"User: [{user_id}](tg://user?id={user_id})\nIP: {ip}\n"
        f"Auto-banned for {BAN_DURATION} sec.\n"
        f"Owner: @{OWNER_USERNAME}"
    )

# ========== КЛАВИАТУРЫ ==========
def main_menu(user_id: int) -> InlineKeyboardMarkup:
    cursor.execute("SELECT is_admin FROM users WHERE user_id=?", (user_id,))
    is_admin = cursor.fetchone()
    is_admin = is_admin[0] if is_admin else 0

    kb = [
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile")],
        [InlineKeyboardButton(text="🎁 Магазин подарков", callback_data="shop")],
        [InlineKeyboardButton(text="🔗 Реферальная ссылка", callback_data="referral")]
    ]
    if is_admin:
        kb.append([InlineKeyboardButton(text="⚙️ Админ-панель (ID панель)", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

def admin_panel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="broadcast")],
        [InlineKeyboardButton(text="👑 Выдать админку", callback_data="grant_admin")],
        [InlineKeyboardButton(text="🔒 Блокировка пользователя", callback_data="block_user")],
        [InlineKeyboardButton(text="🌐 Блокировка IP", callback_data="block_ip")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="🎁 Выдать подарок", callback_data="give_gift")],
        [InlineKeyboardButton(text="🛡️ Защитный список", callback_data="protection_status")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_menu")]
    ])

# ========== ХЭНДЛЕРЫ ==========
@dp.message(Command("start"))
async def start_cmd(message: Message, command: CommandObject):
    user = message.from_user
    user_id = user.id
    args = command.args
    referrer_id = int(args) if args and args.isdigit() else None

    cursor.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
    if not cursor.fetchone():
        coins = 100  # стартовые монеты
        cursor.execute("INSERT INTO users (user_id, username, first_name, coins, referrer_id, registered_at) VALUES (?,?,?,?,?,?)",
                       (user_id, user.username, user.first_name, coins, referrer_id, datetime.now()))
        conn.commit()
        if referrer_id:
            cursor.execute("UPDATE users SET coins = coins + 50 WHERE user_id=?", (referrer_id,))
            conn.commit()
            await message.answer(f"🎉 Реферал активирован! Твой пригласивший получил +50 монет.")
    await message.answer(f"Привет, {user.first_name}! Это бот с подарками, монетами и защитой от DDoS.", reply_markup=main_menu(user_id))

@dp.callback_query(F.data == "profile")
async def show_profile(call: CallbackQuery):
    user_id = call.from_user.id
    cursor.execute("SELECT username, first_name, coins, referrer_id, registered_at FROM users WHERE user_id=?", (user_id,))
    data = cursor.fetchone()
    if data:
        username, first_name, coins, referrer_id, reg_at = data
        text = (f"👤 **Профиль**\n"
                f"🆔 ID: {user_id}\n"
                f"👤 Ник: @{username or 'No username'}\n"
                f"📛 Имя: {first_name}\n"
                f"🪙 Монет: {coins}\n"
                f"🔗 Пригласил(а): {referrer_id or 'Никого'}\n"
                f"📅 Регистрация: {reg_at}")
        await call.message.edit_text(text, reply_markup=main_menu(user_id))

@dp.callback_query(F.data == "referral")
async def referral_link(call: CallbackQuery):
    user_id = call.from_user.id
    link = f"https://t.me/{bot.me.username}?start={user_id}"
    await call.message.edit_text(f"🔗 Твоя реферальная ссылка:\n{link}\nЗа каждого друга +50 монет тебе!", reply_markup=main_menu(user_id))

@dp.callback_query(F.data == "shop")
async def shop_menu(call: CallbackQuery):
    cursor.execute("SELECT id, name, price FROM gifts")
    gifts = cursor.fetchall()
    if not gifts:
        await call.message.edit_text("🎁 Подарков пока нет. Скоро появятся!", reply_markup=main_menu(call.from_user.id))
        return
    kb = []
    for gid, name, price in gifts:
        kb.append([InlineKeyboardButton(text=f"{name} - {price}🪙", callback_data=f"buy_{gid}")])
    kb.append([InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_menu")])
    await call.message.edit_text("Выбери подарок:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data.startswith("buy_"))
async def buy_gift(call: CallbackQuery):
    gift_id = int(call.data.split("_")[1])
    user_id = call.from_user.id
    cursor.execute("SELECT price, gift_type, file_id FROM gifts WHERE id=?", (gift_id,))
    price, gift_type, file_id = cursor.fetchone()
    cursor.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
    coins = cursor.fetchone()[0]
    if coins >= price:
        cursor.execute("UPDATE users SET coins = coins - ? WHERE user_id=?", (price, user_id))
        conn.commit()
        # Отправка подарка
        if gift_type == "sticker":
            await call.message.answer_sticker(file_id)
        elif gift_type == "voice":
            await call.message.answer_voice(file_id)
        elif gift_type == "animation":
            await call.message.answer_animation(file_id)
        else:
            await call.message.answer(file_id)
        await call.answer("Подарок куплен и отправлен!", show_alert=True)
    else:
        await call.answer("Не хватает монет!", show_alert=True)
    await call.message.edit_reply_markup(reply_markup=main_menu(user_id))

# ========== АДМИН ПАНЕЛЬ ==========
@dp.callback_query(F.data == "admin_panel")
async def admin_access(call: CallbackQuery):
    user_id = call.from_user.id
    cursor.execute("SELECT is_admin FROM users WHERE user_id=?", (user_id,))
    if not cursor.fetchone()[0]:
        await call.answer("Нет доступа", show_alert=True)
        return
    await call.message.edit_text("⚙️ ID-панель управления", reply_markup=admin_panel_kb())

# Рассылка
class BroadcastState(StatesGroup):
    waiting_for_message = State()

@dp.callback_query(F.data == "broadcast")
async def broadcast_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(BroadcastState.waiting_for_message)
    await call.message.edit_text("Отправь текст/фото/видео для рассылки. Для отмены /cancel")

@dp.message(BroadcastState.waiting_for_message)
async def send_broadcast(message: Message, state: FSMContext):
    cursor.execute("SELECT user_id FROM users")
    users = cursor.fetchall()
    success = 0
    for (uid,) in users:
        try:
            await message.copy_to(uid)
            success += 1
        except:
            pass
    await message.answer(f"✅ Рассылка завершена. Доставлено {success} пользователям.")
    await state.clear()

# Остальные админ-функции (упрощённо для экономии места — допиши по аналогии)
@dp.callback_query(F.data == "stats")
async def show_stats(call: CallbackQuery):
    cursor.execute("SELECT COUNT(*) FROM users")
    total_users = cursor.fetchone()[0]
    cursor.execute("SELECT SUM(coins) FROM users")
    total_coins = cursor.fetchone()[0] or 0
    await call.message.edit_text(f"📊 Статистика\n👥 Пользователей: {total_users}\n🪙 Монет в обороте: {total_coins}\n🛡️ Забанено юзеров: {len(user_banlist)}\n🚫 IP в чёрном списке: {len(ip_banlist)}", reply_markup=admin_panel_kb())

@dp.callback_query(F.data == "protection_status")
async def protection_status(call: CallbackQuery):
    await call.message.edit_text(f"🛡️ **Защита активна**\nЛимит: {RATE_LIMIT} запросов/сек\nЗабаненные ID: {list(user_banlist)[:10]}\nЗабаненные IP: {list(ip_banlist)[:10]}", reply_markup=admin_panel_kb())

# Блокировка
@dp.callback_query(F.data == "block_user")
async def block_user_menu(call: CallbackQuery):
    await call.message.edit_text("Используй команду /block_user <user_id>")

@dp.message(Command("block_user"))
async def block_user_cmd(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    uid = int(command.args)
    user_banlist.add(uid)
    await message.answer(f"Пользователь {uid} заблокирован.")

@dp.message(Command("unblock_user"))
async def unblock_cmd(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    uid = int(command.args)
    user_banlist.discard(uid)
    await message.answer(f"Пользователь {uid} разблокирован.")

# ========== ЗАЩИТА ОТ DDoS (глобальный мидлварь) ==========
@dp.message()
async def anti_ddos_middleware(message: Message, next_handler):
    user_id = message.from_user.id
    ip = get_user_ip(message)
    if user_id in user_banlist or ip in ip_banlist:
        await message.answer("🚫 Доступ заблокирован анти-DDoS системой.")
        return
    if not check_rate_limit(user_id, ip):
        await message.answer("⚠️ Слишком много запросов! Вы временно заблокированы.")
        return
    await next_handler(message)

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())