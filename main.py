import asyncio
import logging
import csv
import os
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, FSInputFile
from aiogram.exceptions import TelegramRetryAfter

# --- КЛАСС БАЗЫ ДАННЫХ ---

class Database:
    def __init__(self, db_file):
        self.connection = sqlite3.connect(db_file, check_same_thread=False)
        self.cursor = self.connection.cursor()
        self.create_tables()
        self.patch_database() 

    def create_tables(self):
        with self.connection:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    balance REAL DEFAULT 0.0,
                    priority INTEGER DEFAULT 0,
                    total_numbers INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0
                )
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tariffs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    price REAL,
                    duration_min INTEGER DEFAULT 25,
                    is_active INTEGER DEFAULT 1
                )
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS numbers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    phone TEXT,
                    tariff_id TEXT,
                    status TEXT DEFAULT 'Ожидание', 
                    is_priority INTEGER DEFAULT 0,
                    created_at TIMESTAMP,
                    started_at TIMESTAMP,
                    finished_at TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                )
            """)
            self.cursor.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('priority_price', '5.0')")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('priority_name', 'ПРИОРИТЕТ')")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('fake_queue_offset', '0')")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('night_mode', '0')")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('weekend_mode', '0')")

            self.cursor.execute("SELECT COUNT(*) FROM tariffs")
            if self.cursor.fetchone()[0] == 0:
                default_tariffs = [('ХОЛД', 16.0, 60, 1), ('БХ', 7.0, 15, 1), ('БХУШКА', 8.0, 30, 1)]
                self.cursor.executemany(
                    "INSERT INTO tariffs (name, price, duration_min, is_active) VALUES (?, ?, ?, ?)", 
                    default_tariffs
                )

    def patch_database(self):
        try: self.cursor.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0")
        except: pass
        try: self.cursor.execute("ALTER TABLE tariffs ADD COLUMN is_active INTEGER DEFAULT 1")
        except: pass
        try: self.cursor.execute("ALTER TABLE numbers ADD COLUMN is_priority INTEGER DEFAULT 0")
        except: pass

    def toggle_night_mode(self):
        with self.connection:
            current = self.cursor.execute("SELECT value FROM settings WHERE key = 'night_mode'").fetchone()[0]
            new_val = '1' if current == '0' else '0'
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'night_mode'", (new_val,))
            return new_val == '1'

    def is_night_mode(self):
        res = self.cursor.execute("SELECT value FROM settings WHERE key = 'night_mode'").fetchone()
        return res and res[0] == '1'

    def toggle_weekend_mode(self):
        with self.connection:
            current = self.cursor.execute("SELECT value FROM settings WHERE key = 'weekend_mode'").fetchone()[0]
            new_val = '1' if current == '0' else '0'
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'weekend_mode'", (new_val,))
            return new_val == '1'

    def is_weekend_mode(self):
        res = self.cursor.execute("SELECT value FROM settings WHERE key = 'weekend_mode'").fetchone()
        return res and res[0] == '1'

    def get_fake_offset(self):
        res = self.cursor.execute("SELECT value FROM settings WHERE key = 'fake_queue_offset'").fetchone()
        return int(res[0]) if res else 0

    def set_fake_offset(self, value):
        with self.connection:
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'fake_queue_offset'", (str(value),))

    def toggle_ban(self, user_id, ban_status):
        with self.connection:
            self.cursor.execute("UPDATE users SET is_banned = ? WHERE user_id = ?", (ban_status, user_id))

    def is_user_banned(self, user_id):
        res = self.cursor.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res and res[0] == 1

    def toggle_tariff_status(self, tariff_id):
        with self.connection:
            self.cursor.execute("UPDATE tariffs SET is_active = 1 - is_active WHERE id = ?", (tariff_id,))

    def get_active_tariffs(self):
        return self.cursor.execute("SELECT id, name, price, duration_min FROM tariffs WHERE is_active = 1").fetchall()

    def get_all_tariffs_admin(self):
        return self.cursor.execute("SELECT id, name, price, duration_min, is_active FROM tariffs").fetchall()

    def get_priority_settings(self):
        price = self.cursor.execute("SELECT value FROM settings WHERE key = 'priority_price'").fetchone()
        name = self.cursor.execute("SELECT value FROM settings WHERE key = 'priority_name'").fetchone()
        return (float(price[0]) if price else 5.0, name[0] if name else "ПРИОРИТЕТ")

    def set_priority_price(self, price):
        with self.connection:
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'priority_price'", (str(price),))

    def set_priority_name(self, name):
        with self.connection:
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'priority_name'", (str(name),))

    def add_user(self, user_id, username):
        with self.connection:
            self.cursor.execute("INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)", (user_id, username))
            self.cursor.execute("UPDATE users SET username = ? WHERE user_id = ?", (username, user_id))

    def get_user_stats(self, user_id):
        res = self.cursor.execute("SELECT total_numbers, balance FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res if res else (0, 0.0)

    def get_all_users_ids(self):
        res = self.cursor.execute("SELECT user_id FROM users").fetchall()
        return [row[0] for row in res]

    def is_admin(self, user_id):
        res = self.cursor.execute("SELECT priority FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res and res[0] >= 1
    
    def add_admin(self, user_id):
        with self.connection:
            self.cursor.execute("INSERT OR IGNORE INTO users (user_id, priority) VALUES (?, 1)", (user_id,))
            self.cursor.execute("UPDATE users SET priority = 1 WHERE user_id = ?", (user_id,))

    def remove_admin(self, user_id):
        with self.connection:
            self.cursor.execute("UPDATE users SET priority = 0 WHERE user_id = ?", (user_id,))

    def get_admins_list(self):
        return self.cursor.execute("SELECT user_id, username FROM users WHERE priority >= 1").fetchall()

    def update_tariff_full(self, tariff_id, new_name, new_price, new_duration):
        with self.connection:
            self.cursor.execute(
                "UPDATE tariffs SET name = ?, price = ?, duration_min = ? WHERE id = ?", 
                (new_name, new_price, new_duration, tariff_id)
            )

    def add_number(self, user_id, phone, tariff_id, is_priority=0):
        with self.connection:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.cursor.execute(
                "INSERT INTO numbers (user_id, phone, tariff_id, status, is_priority, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, phone, str(tariff_id), 'Ожидание', is_priority, now)
            )
            self.cursor.execute("UPDATE users SET total_numbers = total_numbers + 1 WHERE user_id = ?", (user_id,))

    def get_queue_count(self):
        res = self.cursor.execute("SELECT COUNT(*) FROM numbers WHERE status = 'Ожидание'").fetchone()
        return res[0] if res else 0

    def clear_all_queue(self):
        with self.connection:
            self.cursor.execute("DELETE FROM numbers WHERE status = 'Ожидание'")

    def get_next_number_from_queue(self):
        return self.cursor.execute("""
            SELECT n.id, n.phone, n.user_id, u.username, n.is_priority 
            FROM numbers n 
            LEFT JOIN users u ON n.user_id = u.user_id 
            WHERE n.status = 'Ожидание' 
            ORDER BY n.is_priority DESC, n.created_at ASC LIMIT 1
        """).fetchone()

    def set_number_vstal(self, number_id):
        with self.connection:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.cursor.execute("UPDATE numbers SET status = 'В работе', started_at = ? WHERE id = ?", (now, number_id))
            res = self.cursor.execute("SELECT user_id FROM numbers WHERE id = ?", (number_id,)).fetchone()
            return res[0] if res else None

    def set_number_slet(self, number_id):
        with self.connection:
            res = self.cursor.execute("""
                SELECT n.started_at, n.user_id, t.duration_min 
                FROM numbers n 
                JOIN tariffs t ON n.tariff_id = t.id 
                WHERE n.id = ?
            """, (number_id,)).fetchone()
            
            if not res or not res[0]: return None
            
            start_time = datetime.strptime(str(res[0]).split('.')[0], '%Y-%m-%d %H:%M:%S')
            target_dur = res[2]
            diff_seconds = (datetime.now() - start_time).total_seconds()
            minutes = int(diff_seconds // 60)
            seconds = int(diff_seconds % 60)
            
            time_str = f"{minutes}м {seconds}с"
            final_status = f"ОТСТОЯЛ ({time_str})" if minutes >= target_dur else f"СЛЕТ ({time_str})"
            finish_now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            self.cursor.execute("UPDATE numbers SET status = ?, finished_at = ? WHERE id = ?", (final_status, finish_now, number_id))
            return {"user_id": res[1], "status": final_status, "time": time_str}

    def delete_number_with_error(self, number_id):
        with self.connection:
            res = self.cursor.execute("SELECT user_id FROM numbers WHERE id = ?", (number_id,)).fetchone()
            self.cursor.execute("DELETE FROM numbers WHERE id = ?", (number_id,))
            return res[0] if res else None

    def get_user_archive(self, user_id):
        return self.cursor.execute("""
            SELECT n.phone, n.status, n.finished_at, t.name
            FROM numbers n
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            WHERE n.user_id = ? AND (n.status LIKE 'ОТСТОЯЛ%' OR n.status LIKE 'СЛЕТ%')
            ORDER BY n.id DESC LIMIT 15
        """, (user_id,)).fetchall()

    def get_all_numbers_raw(self):
        return self.cursor.execute("""
            SELECT n.id, n.phone, u.username, n.status, t.name, n.created_at, n.finished_at
            FROM numbers n 
            LEFT JOIN users u ON n.user_id = u.user_id
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            ORDER BY n.created_at DESC
        """).fetchall()

    def get_all_numbers_limit(self, limit=10):
        return self.cursor.execute("""
            SELECT n.phone, u.username, n.status, t.name 
            FROM numbers n
            LEFT JOIN users u ON n.user_id = u.user_id
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            ORDER BY n.created_at DESC
            LIMIT ?
        """, (limit,)).fetchall()

    def get_user_position(self, user_id):
        target = self.cursor.execute("""
            SELECT created_at, is_priority 
            FROM numbers 
            WHERE user_id = ? AND status = 'Ожидание' 
            ORDER BY is_priority DESC, created_at ASC LIMIT 1
        """, (user_id,)).fetchone()
        
        if not target: return None
            
        t_created, t_priority = target

        if t_priority == 1:
            res = self.cursor.execute("""
                SELECT COUNT(*) FROM numbers 
                WHERE status = 'Ожидание' AND is_priority = 1 AND created_at < ?
            """, (t_created,)).fetchone()
        else:
            res = self.cursor.execute("""
                SELECT COUNT(*) FROM numbers 
                WHERE status = 'Ожидание' AND (is_priority = 1 OR (is_priority = 0 AND created_at < ?))
            """, (t_created,)).fetchone()
            
        return res[0] + 1 if res else 1

# --- КОНФИГУРАЦИЯ БОТА ---

TOKEN = "8168150477:AAGX0s9L3KTIBB0X-wuFke7AIVUPcXaBigU"
ADMIN_IDS = [8260066747] 

bot = Bot(token=TOKEN)
dp = Dispatcher()
db = Database("bot_database.db")

class Form(StatesGroup):
    waiting_for_number = State()
    waiting_for_new_admin_id = State()
    waiting_for_broadcast_text = State()
    waiting_for_tariff_price = State()
    waiting_for_reply_text = State()
    waiting_for_tariff_name = State()
    waiting_for_tariff_duration = State()
    waiting_for_priority_price = State()
    waiting_for_priority_name = State()
    waiting_for_ban_id = State()
    waiting_for_fake_value = State()

# --- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ---

async def notify_all_users(bot: Bot, db: Database, text: str):
    users = db.get_all_users_ids()
    count = 0
    for user_id in users:
        try:
            await bot.send_message(user_id, text, parse_mode="Markdown")
            count += 1
            await asyncio.sleep(0.05) 
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
        except Exception:
            continue
    return count

# --- КЛАВИАТУРЫ ---

def get_main_menu():
    buttons = [
        [InlineKeyboardButton(text="Сдать КЗ номер 😁", callback_data="give_number")],
        [InlineKeyboardButton(text="Текущая очередь", callback_data="queue"),
         InlineKeyboardButton(text="Архив", callback_data="archive")],
        [InlineKeyboardButton(text="Мой профиль", callback_data="profile")],
        [InlineKeyboardButton(text="Техподдержка", url="https://t.me/magic_work_official")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_admin_keyboard(is_super_admin: bool):
    n_mode = db.is_night_mode()
    w_mode = db.is_weekend_mode()
    
    n_text = "🌙 Ночь: Вкл" if n_mode else "☀️ Ночь: Выкл"
    w_text = "🏖 Выходной: Вкл" if w_mode else "⚒ Будни: Выкл"
    
    buttons = [
        [InlineKeyboardButton(text="🚀 ВЗЯТЬ НОМЕР", callback_data="admin_take_fast")],
        [InlineKeyboardButton(text="📂 База номеров", callback_data="admin_base")],
        [InlineKeyboardButton(text="⚙️ Управление тарифами", callback_data="admin_tariffs")]
    ]
    if is_super_admin:
        buttons.append([
            InlineKeyboardButton(text=n_text, callback_data="admin_toggle_night"),
            InlineKeyboardButton(text=w_text, callback_data="admin_toggle_weekend")
        ])
        buttons.append([InlineKeyboardButton(text="🎭 Настройка Фейк Очереди", callback_data="admin_fake_queue")])
        buttons.append([InlineKeyboardButton(text="⭐ Настройка Приоритета", callback_data="admin_edit_priority")])
        buttons.append([InlineKeyboardButton(text="🚫 Управление банами", callback_data="admin_ban_menu")])
        buttons.append([InlineKeyboardButton(text="📊 Сколько очереди", callback_data="admin_count_queue"),
                        InlineKeyboardButton(text="🗑 Очистить очередь", callback_data="admin_clear_queue_start")])
        buttons.append([InlineKeyboardButton(text="📢 Рассылка", callback_data="admin_broadcast")])
        buttons.append([
            InlineKeyboardButton(text="➕ Добавить оператора", callback_data="admin_add_new"),
            InlineKeyboardButton(text="➖ Снять оператора", callback_data="admin_remove_start")
        ])
        buttons.append([InlineKeyboardButton(text="📋 Список админов", callback_data="admin_list")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# --- ОБРАБОТЧИКИ ---

@dp.message(Command("start"))
async def start_cmd(message: types.Message):
    if db.is_user_banned(message.from_user.id): return
    db.add_user(message.from_user.id, message.from_user.username)
    await message.answer("👋 Приветствуем в Magic Work Team!", reply_markup=get_main_menu())

@dp.callback_query(F.data == "admin_toggle_night")
async def admin_toggle_night(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id not in ADMIN_IDS: return
    is_night = db.toggle_night_mode()
    
    if not is_night:
        await callback.answer("☀️ Режим включен!", show_alert=True)
        text = "☀️ **Мы открылись!**\n\nОператоры на месте и готовы принимать ваши номера. Заходите! 🚀"
        await notify_all_users(bot, db, text)
    else:
        await callback.answer("🌙 Ночной режим включен.", show_alert=True)
    
    await back_adm(callback)

@dp.callback_query(F.data == "admin_toggle_weekend")
async def admin_toggle_weekend(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    is_weekend = db.toggle_weekend_mode()
    status = "ВКЛЮЧЕН" if is_weekend else "ВЫКЛЮЧЕН"
    await callback.answer(f"Режим выходного {status}", show_alert=True)
    await back_adm(callback)

@dp.callback_query(F.data == "give_number")
async def choose_tariff(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    
    if db.is_weekend_mode():
        return await callback.answer("🏖 Сегодня у команды выходной! Приходите позже.", show_alert=True)
    
    if db.is_night_mode():
        return await callback.answer("🌙 Сейчас ночной режим. Прием номеров приостановлен.", show_alert=True)

    tariffs = db.get_active_tariffs()
    p_price, p_name = db.get_priority_settings()
    
    if not tariffs:
        return await callback.answer("❌ Нет доступных тарифов.", show_alert=True)

    buttons = []
    for t in tariffs:
        buttons.append([InlineKeyboardButton(text=f"{t[1]} ({t[3]}м/${t[2]})", callback_data=f"tariff_{t[0]}_0")])
        total_p_price = t[2] + p_price
        buttons.append([InlineKeyboardButton(text=f"⭐ {p_name} (${total_p_price})", callback_data=f"tariff_{t[0]}_1")])
    
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")])
    await callback.message.edit_text("Выберите тип сдачи номера:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@dp.callback_query(F.data == "admin_panel_back")
async def back_adm(callback: CallbackQuery, state: FSMContext = None):
    if state: await state.clear()
    is_super = callback.from_user.id in ADMIN_IDS
    if is_super or db.is_admin(callback.from_user.id):
        await callback.message.edit_text("🔧 **Админ-панель**", reply_markup=get_admin_keyboard(is_super))

@dp.callback_query(F.data == "admin_remove_start")
async def admin_list_manual_handler(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    admins = db.get_admins_list()
    if not admins:
        return await callback.message.edit_text("Список пуст", reply_markup=get_admin_keyboard(True))
    kb = [[InlineKeyboardButton(text=f"❌ {a[1] or a[0]}", callback_data=f"rem_adm_{a[0]}")] for a in admins]
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")])
    await callback.message.edit_text("Выберите кого снять:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data.startswith("rem_adm_"))
async def process_rem_admin(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    db.remove_admin(int(callback.data.split("_")[2]))
    await callback.answer("Оператор снят")
    await admin_list_manual_handler(callback)

# --- ОСТАЛЬНЫЕ ОБРАБОТЧИКИ ОСТАЮТСЯ БЕЗ ИЗМЕНЕНИЙ (ВЗЯТЬ НОМЕР, ПРОФИЛЬ И Т.Д.) ---
# ... (Копируйте остальные функции из вашего исходного кода сюда) ...

@dp.callback_query(F.data == "profile")
async def show_profile(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    stats = db.get_user_stats(callback.from_user.id)
    text = (f"👤 **Профиль:** @{callback.from_user.username or 'User'}\n"
            f"🆔 ID: `{callback.from_user.id}`\n\n📊 Сдано: **{stats[0]}**\n💰 Баланс: **${stats[1]}**")
    await callback.message.edit_text(text, reply_markup=get_main_menu(), parse_mode="Markdown")

@dp.callback_query(F.data == "back_to_main")
async def back_to_main(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    await callback.message.edit_text("👋 Приветствуем в Magic Work Team!", reply_markup=get_main_menu())

@dp.message(Command("admin"))
async def admin_panel_cmd(message: types.Message):
    user_id = message.from_user.id
    is_super = user_id in ADMIN_IDS
    if is_super or db.is_admin(user_id):
        await message.answer("🔧 **Админ-панель**", reply_markup=get_admin_keyboard(is_super), parse_mode="Markdown")
    else:
        await message.answer("❌ Нет прав.")

async def main():
    logging.basicConfig(level=logging.INFO)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())