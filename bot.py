import asyncio
import sqlite3
import os
import calendar
from datetime import datetime, timedelta
from typing import Optional
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, Router, F
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
    BotCommand, BotCommandScopeChat
)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = list(map(int, os.getenv("ADMIN_IDS", "").split(","))) if os.getenv("ADMIN_IDS") else []

# Ссылки для социальных сетей и согласия (можно настроить в .env)
PRIVACY_POLICY_URL = os.getenv("PRIVACY_POLICY_URL", "https://docs.yandex.ru/docs/view?url=ВАША_ССЫЛКА")
TELEGRAM_CHANNEL = os.getenv("TELEGRAM_CHANNEL", "")
INSTAGRAM = os.getenv("INSTAGRAM", "")
VKONTAKTE = os.getenv("VKONTAKTE", "")
WHATSAPP = os.getenv("WHATSAPP", "")
WEBSITE = os.getenv("WEBSITE", "")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
router = Router()


# ==================== DATABASE ====================
def init_db():
    conn = sqlite3.connect("salon.db")
    c = conn.cursor()

    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE,
        username TEXT,
        full_name TEXT,
        phone TEXT,
        notifications INTEGER DEFAULT 1,
        gdpr_consent INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")

    # Миграция: добавляем новые колонки если их нет
    c.execute("PRAGMA table_info(users)")
    columns = [col[1] for col in c.fetchall()]
    if 'notifications' not in columns:
        c.execute("ALTER TABLE users ADD COLUMN notifications INTEGER DEFAULT 1")
    if 'created_at' not in columns:
        c.execute("ALTER TABLE users ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP")
    if 'gdpr_consent' not in columns:
        c.execute("ALTER TABLE users ADD COLUMN gdpr_consent INTEGER DEFAULT 0")

    c.execute("""CREATE TABLE IF NOT EXISTS services (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        description TEXT,
        price REAL,
        duration INTEGER DEFAULT 60
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS appointments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        service_id INTEGER,
        date TEXT,
        time TEXT,
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(user_id),
        FOREIGN KEY (service_id) REFERENCES services(id)
    )""")

    c.execute("""CREATE TABLE IF NOT EXISTS work_hours (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day_of_week INTEGER,
        start_time TEXT DEFAULT '09:00',
        end_time TEXT DEFAULT '18:00',
        is_working INTEGER DEFAULT 1
    )""")

    # Инициализация рабочих часов
    c.execute("SELECT COUNT(*) FROM work_hours")
    if c.fetchone()[0] == 0:
        for day in range(7):
            is_working = 1 if day < 6 else 0  # Воскресенье выходной
            c.execute("INSERT INTO work_hours (day_of_week, is_working) VALUES (?, ?)", (day, is_working))

    # Таблица для социальных сетей
    c.execute("""CREATE TABLE IF NOT EXISTS social_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT UNIQUE,
        url TEXT,
        is_active INTEGER DEFAULT 1
    )""")

    conn.commit()
    conn.close()


def get_db():
    return sqlite3.connect("salon.db")


# ==================== STATES ====================
class UserStates(StatesGroup):
    waiting_phone = State()
    selecting_service = State()
    selecting_date = State()
    selecting_time = State()


class AdminStates(StatesGroup):
    waiting_service_name = State()
    waiting_service_desc = State()
    waiting_service_price = State()
    waiting_service_duration = State()
    editing_service = State()
    waiting_work_start_time = State()
    waiting_work_end_time = State()


# ==================== KEYBOARDS ====================
def main_menu_kb(user_id: int) -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton(text="📋 Услуги"), KeyboardButton(text="📅 Записаться")],
        [KeyboardButton(text="👤 Мой профиль"), KeyboardButton(text="🌐 Наши соцсети")]
    ]
    if user_id in ADMIN_IDS:
        buttons.append([KeyboardButton(text="🔐 Админ-панель")])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def back_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🔙 Назад")]],
        resize_keyboard=True
    )


def phone_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить номер", request_contact=True)]],
        resize_keyboard=True
    )


def services_inline_kb(for_booking: bool = False) -> InlineKeyboardMarkup:
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, name, price FROM services")
    services = c.fetchall()
    conn.close()

    buttons = []
    prefix = "book_" if for_booking else "view_"
    for s in services:
        # Формируем текст кнопки с ценой или без
        if s[2] is not None:  # если цена указана
            button_text = f"{s[1]} — {s[2]}₽"
        else:
            button_text = s[1]
        
        buttons.append([InlineKeyboardButton(
            text=button_text,
            callback_data=f"{prefix}service_{s[0]}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_main")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def calendar_kb(year: int, month: int) -> InlineKeyboardMarkup:
    buttons = []

    # Заголовок с месяцем и годом
    month_names = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
                   "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
    buttons.append([InlineKeyboardButton(
        text=f"📅 {month_names[month]} {year}",
        callback_data="ignore"
    )])

    # Дни недели
    days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    buttons.append([InlineKeyboardButton(text=d, callback_data="ignore") for d in days])

    # Календарь
    cal = calendar.monthcalendar(year, month)
    today = datetime.now().date()

    conn = get_db()
    c = conn.cursor()

    for week in cal:
        row = []
        for i, day in enumerate(week):
            if day == 0:
                row.append(InlineKeyboardButton(text=" ", callback_data="ignore"))
            else:
                date = datetime(year, month, day).date()
                # Проверяем рабочий ли день
                c.execute("SELECT is_working FROM work_hours WHERE day_of_week = ?", (i,))
                result = c.fetchone()
                is_working = result[0] if result else 1

                if date < today or not is_working:
                    row.append(InlineKeyboardButton(text="✖️", callback_data="ignore"))
                else:
                    row.append(InlineKeyboardButton(
                        text=str(day),
                        callback_data=f"date_{year}_{month}_{day}"
                    ))
        buttons.append(row)

    conn.close()

    # Навигация по месяцам
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    # Ограничиваем навигацию (не раньше текущего месяца, не позже +3 месяцев)
    nav_buttons = []
    if datetime(prev_year, prev_month, 1).date() >= datetime(today.year, today.month, 1).date():
        nav_buttons.append(InlineKeyboardButton(text="◀️", callback_data=f"cal_{prev_year}_{prev_month}"))
    else:
        nav_buttons.append(InlineKeyboardButton(text=" ", callback_data="ignore"))

    max_date = today + timedelta(days=90)
    if datetime(next_year, next_month, 1).date() <= datetime(max_date.year, max_date.month, 1).date():
        nav_buttons.append(InlineKeyboardButton(text="▶️", callback_data=f"cal_{next_year}_{next_month}"))
    else:
        nav_buttons.append(InlineKeyboardButton(text=" ", callback_data="ignore"))

    buttons.append(nav_buttons)
    buttons.append([InlineKeyboardButton(text="🔙 Назад к услугам", callback_data="back_services")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def time_slots_kb(date_str: str, service_id: int) -> InlineKeyboardMarkup:
    conn = get_db()
    c = conn.cursor()

    # Получаем длительность услуги
    c.execute("SELECT duration FROM services WHERE id = ?", (service_id,))
    result = c.fetchone()
    # Если duration NULL или не указан, используем 60 минут по умолчанию
    duration = result[0] if (result and result[0] is not None) else 60

    # Получаем день недели
    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    day_of_week = date_obj.weekday()

    # Получаем рабочие часы
    c.execute("SELECT start_time, end_time FROM work_hours WHERE day_of_week = ?", (day_of_week,))
    hours = c.fetchone()
    start = datetime.strptime(hours[0] if hours else "09:00", "%H:%M")
    end = datetime.strptime(hours[1] if hours else "18:00", "%H:%M")

    # Получаем занятые слоты
    c.execute("""SELECT time FROM appointments 
                 WHERE date = ? AND status = 'active'""", (date_str,))
    booked = [r[0] for r in c.fetchall()]
    conn.close()

    buttons = []
    row = []
    current = start

    while current + timedelta(minutes=duration) <= end:
        time_str = current.strftime("%H:%M")
        if time_str in booked:
            # Занятый слот
            row.append(InlineKeyboardButton(text=f"❌ {time_str}", callback_data="ignore"))
        else:
            row.append(InlineKeyboardButton(
                text=f"🕐 {time_str}",
                callback_data=f"time_{date_str}_{time_str}"
            ))

        if len(row) == 3:
            buttons.append(row)
            row = []

        current += timedelta(minutes=30)

    if row:
        buttons.append(row)

    buttons.append([InlineKeyboardButton(text="🔙 Назад к календарю", callback_data="back_calendar")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def admin_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить услугу", callback_data="admin_add_service")],
        [InlineKeyboardButton(text="📝 Редактировать услуги", callback_data="admin_edit_services")],
        [InlineKeyboardButton(text="📊 Все записи", callback_data="admin_appointments")],
        [InlineKeyboardButton(text="📆 Записи на сегодня", callback_data="admin_today")],
        [InlineKeyboardButton(text="⚙️ Рабочие часы", callback_data="admin_hours")],
        [InlineKeyboardButton(text="🌐 Управление соцсетями", callback_data="admin_social")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_main")]
    ])


def confirm_booking_kb(service_id: int, date: str, time: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"confirm_{service_id}_{date}_{time}")],
        [InlineKeyboardButton(text="❌ Отменить", callback_data="back_services")]
    ])


def my_appointments_kb(appointments: list) -> InlineKeyboardMarkup:
    buttons = []
    for a in appointments:
        buttons.append([InlineKeyboardButton(
            text=f"❌ Отменить: {a[4]} {a[5]} - {a[2]}",
            callback_data=f"cancel_{a[0]}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад в профиль", callback_data="back_profile")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def profile_kb(notifications_on: bool) -> InlineKeyboardMarkup:
    notif_text = "🔔 Уведомления: ВКЛ" if notifications_on else "🔕 Уведомления: ВЫКЛ"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📖 Мои записи", callback_data="my_appointments")],
        [InlineKeyboardButton(text=notif_text, callback_data="toggle_notifications")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_main")]
    ])


def gdpr_consent_kb() -> InlineKeyboardMarkup:
    """Клавиатура для согласия на обработку персональных данных"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="☑️ Согласие на обработку персональных данных", callback_data="gdpr_accept")]
    ])


# ==================== COMMANDS ====================
async def set_commands(user_id: int):
    """Устанавливает команды для бота"""
    commands = [
        BotCommand(command="start", description="🏠 Главное меню"),
    ]
    if user_id in ADMIN_IDS:
        commands.append(BotCommand(command="admin", description="🔐 Админ-панель"))
    
    await bot.set_my_commands(commands, scope=BotCommandScopeChat(chat_id=user_id))


# ==================== HANDLERS ====================
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id

    # Регистрируем пользователя
    conn = get_db()
    c = conn.cursor()
    c.execute("""INSERT OR IGNORE INTO users (user_id, username, full_name) 
                 VALUES (?, ?, ?)""",
              (user_id, message.from_user.username, message.from_user.full_name))
    conn.commit()
    conn.close()

    # Устанавливаем команды
    await set_commands(user_id)

    await message.answer(
        f"<b>👋 Добро пожаловать в салон красоты!</b>\n\n"
        f"Я помогу вам записаться на услуги.\n"
        f"Выберите действие в меню ниже:",
        reply_markup=main_menu_kb(user_id)
    )


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ У вас нет доступа к админ-панели.")
        return

    await message.answer(
        "<b>🔐 Админ-панель</b>\n\nВыберите действие:",
        reply_markup=admin_menu_kb()
    )


async def set_commands(user_id: int):
    commands = [BotCommand(command="start", description="🏠 Старт")]
    if user_id in ADMIN_IDS:
        commands.append(BotCommand(command="admin", description="🔐 Админ-панель"))
    try:
        await bot.set_my_commands(commands, scope=BotCommandScopeChat(chat_id=user_id))
    except:
        pass


# ==================== MAIN MENU HANDLERS ====================
@router.message(F.text == "📋 Услуги")
async def show_services(message: Message):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, name, description, price, duration FROM services")
    services = c.fetchall()
    conn.close()

    if not services:
        await message.answer("😔 Пока нет доступных услуг.")
        return

    text = "<b>📋 Наши услуги:</b>\n\n"
    for s in services:
        text += f"<b>• {s[1]}</b>\n"
        text += f"  📝 {s[2]}\n"
        
        # Формируем строку с ценой и длительностью
        details = []
        if s[3] is not None:  # price
            details.append(f"💰 {s[3]}₽")
        if s[4] is not None:  # duration
            details.append(f"⏱ {s[4]} мин")
        
        if details:
            text += "  " + " | ".join(details) + "\n\n"
        else:
            text += "\n"

    await message.answer(text, reply_markup=main_menu_kb(message.from_user.id))


@router.message(F.text == "📅 Записаться")
async def start_booking(message: Message, state: FSMContext):
    conn = get_db()
    c = conn.cursor()
    
    # Проверяем согласие на обработку персональных данных
    c.execute("SELECT phone, gdpr_consent FROM users WHERE user_id = ?", (message.from_user.id,))
    user = c.fetchone()
    conn.close()

    # Если пользователь не дал согласие
    if not user or not user[1]:
        await message.answer(
            "Для продолжения нажмите кнопку:",
            reply_markup=gdpr_consent_kb()
        )
        return

    # Если нет номера телефона
    if not user or not user[0]:
        await state.set_state(UserStates.waiting_phone)
        await message.answer(
            "📱 Для записи нам нужен ваш номер телефона.\n"
            "Нажмите кнопку ниже:",
            reply_markup=phone_kb()
        )
        return

    await message.answer(
        "<b>📅 Выберите услугу для записи:</b>",
        reply_markup=services_inline_kb(for_booking=True)
    )


@router.message(UserStates.waiting_phone, F.contact)
async def process_phone(message: Message, state: FSMContext):
    phone = message.contact.phone_number
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE users SET phone = ? WHERE user_id = ?", (phone, message.from_user.id))
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(
        "✅ Номер сохранён!",
        reply_markup=main_menu_kb(message.from_user.id)
    )
    await message.answer(
        "<b>📅 Выберите услугу для записи:</b>",
        reply_markup=services_inline_kb(for_booking=True)
    )


@router.message(F.text == "👤 Мой профиль")
async def show_profile(message: Message):
    user_id = message.from_user.id

    conn = get_db()
    c = conn.cursor()

    # Получаем данные пользователя
    c.execute("SELECT phone, notifications, created_at FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()

    # Считаем статистику
    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'active' AND date >= date('now')""", (user_id,))
    active_count = c.fetchone()[0]

    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'active' AND date < date('now')""", (user_id,))
    completed_count = c.fetchone()[0]

    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'cancelled'""", (user_id,))
    cancelled_count = c.fetchone()[0]

    c.execute("""SELECT COALESCE(SUM(s.price), 0) FROM appointments a
                 JOIN services s ON a.service_id = s.id
                 WHERE a.user_id = ? AND a.status = 'active' AND a.date < date('now')""", (user_id,))
    total_spent = c.fetchone()[0]

    conn.close()

    phone = user[0] if user and user[0] else "не указан"
    notifications = user[1] if user else 1
    notif_status = "🔔 Включены" if notifications else "🔕 Выключены"

    text = (
        f"<b>👤 Ваш профиль</b>\n\n"
        f"📱 <b>Телефон:</b> {phone}\n"
        f"🔔 <b>Уведомления:</b> {notif_status}\n\n"
        f"<b>📊 Статистика:</b>\n"
        f"├ Активных записей: {active_count}\n"
        f"├ Завершённых: {completed_count}\n"
        f"├ Отменённых: {cancelled_count}\n"
        f"└ Потрачено: {total_spent}₽"
    )

    await message.answer(text, reply_markup=profile_kb(notifications))


@router.callback_query(F.data == "my_appointments")
async def show_my_appointments(callback: CallbackQuery):
    conn = get_db()
    c = conn.cursor()
    c.execute("""SELECT a.id, a.user_id, s.name, s.price, a.date, a.time, a.status
                 FROM appointments a
                 JOIN services s ON a.service_id = s.id
                 WHERE a.user_id = ? AND a.status = 'active' AND a.date >= date('now')
                 ORDER BY a.date, a.time""", (callback.from_user.id,))
    appointments = c.fetchall()
    conn.close()

    if not appointments:
        await callback.message.edit_text(
            "📖 У вас пока нет активных записей.\n\n"
            "Нажмите «📅 Записаться» чтобы выбрать услугу.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад в профиль", callback_data="back_profile")]
            ])
        )
        return

    text = "<b>📖 Ваши записи:</b>\n\n"
    for a in appointments:
        date_obj = datetime.strptime(a[4], "%Y-%m-%d")
        price_text = f"{a[3]}₽" if a[3] is not None else "цена не указана"
        text += f"📌 <b>{a[2]}</b>\n"
        text += f"   📅 {date_obj.strftime('%d.%m.%Y')} в {a[5]}\n"
        text += f"   💰 {price_text}\n\n"

    await callback.message.edit_text(text, reply_markup=my_appointments_kb(appointments))


@router.callback_query(F.data == "toggle_notifications")
async def toggle_notifications(callback: CallbackQuery):
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE users SET notifications = NOT notifications WHERE user_id = ?", (callback.from_user.id,))
    c.execute("SELECT notifications FROM users WHERE user_id = ?", (callback.from_user.id,))
    new_status = c.fetchone()[0]
    conn.commit()
    conn.close()

    status_text = "включены 🔔" if new_status else "выключены 🔕"
    await callback.answer(f"Уведомления {status_text}")

    # Обновляем сообщение профиля
    await show_profile_update(callback, new_status)


async def show_profile_update(callback: CallbackQuery, notifications: int):
    user_id = callback.from_user.id

    conn = get_db()
    c = conn.cursor()

    c.execute("SELECT phone FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()

    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'active' AND date >= date('now')""", (user_id,))
    active_count = c.fetchone()[0]

    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'active' AND date < date('now')""", (user_id,))
    completed_count = c.fetchone()[0]

    c.execute("""SELECT COUNT(*) FROM appointments 
                 WHERE user_id = ? AND status = 'cancelled'""", (user_id,))
    cancelled_count = c.fetchone()[0]

    c.execute("""SELECT COALESCE(SUM(s.price), 0) FROM appointments a
                 JOIN services s ON a.service_id = s.id
                 WHERE a.user_id = ? AND a.status = 'active' AND a.date < date('now')""", (user_id,))
    total_spent = c.fetchone()[0]

    conn.close()

    phone = user[0] if user and user[0] else "не указан"
    notif_status = "🔔 Включены" if notifications else "🔕 Выключены"

    text = (
        f"<b>👤 Ваш профиль</b>\n\n"
        f"📱 <b>Телефон:</b> {phone}\n"
        f"🔔 <b>Уведомления:</b> {notif_status}\n\n"
        f"<b>📊 Статистика:</b>\n"
        f"├ Активных записей: {active_count}\n"
        f"├ Завершённых: {completed_count}\n"
        f"├ Отменённых: {cancelled_count}\n"
        f"└ Потрачено: {total_spent}₽"
    )

    await callback.message.edit_text(text, reply_markup=profile_kb(notifications))


@router.callback_query(F.data == "back_profile")
async def back_to_profile(callback: CallbackQuery):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT notifications FROM users WHERE user_id = ?", (callback.from_user.id,))
    result = c.fetchone()
    conn.close()
    notifications = result[0] if result else 1
    await show_profile_update(callback, notifications)


@router.message(F.text == "ℹ️ О нас")
async def about_us(message: Message):
    await message.answer(
        "<b>💈 О нашем салоне</b>\n\n"
        "Мы рады приветствовать вас в нашем салоне красоты!\n\n"
        "📍 <b>Адрес:</b> ул. Примерная, д. 1\n"
        "📞 <b>Телефон:</b> +7 (999) 123-45-67\n"
        "🕐 <b>Режим работы:</b> Пн-Сб 9:00-18:00\n\n"
        "Мы всегда рады видеть вас! 💖",
        reply_markup=main_menu_kb(message.from_user.id)
    )


@router.message(F.text == "🔐 Админ-панель")
async def admin_panel_btn(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    await cmd_admin(message)


@router.message(F.text == "🔙 Назад")
async def back_to_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("🏠 Главное меню:", reply_markup=main_menu_kb(message.from_user.id))


# ==================== BOOKING CALLBACKS ====================
@router.callback_query(F.data.startswith("book_service_"))
async def select_service_for_booking(callback: CallbackQuery, state: FSMContext):
    service_id = int(callback.data.split("_")[2])
    await state.update_data(service_id=service_id)

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name FROM services WHERE id = ?", (service_id,))
    service = c.fetchone()
    conn.close()

    await callback.answer()  # Подтверждаем нажатие
    
    now = datetime.now()
    await callback.message.edit_text(
        f"<b>📅 Выберите дату для записи на:</b>\n{service[0]}",
        reply_markup=calendar_kb(now.year, now.month)
    )


@router.callback_query(F.data.startswith("cal_"))
async def navigate_calendar(callback: CallbackQuery, state: FSMContext):
    _, year, month = callback.data.split("_")
    data = await state.get_data()
    service_id = data.get("service_id")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name FROM services WHERE id = ?", (service_id,))
    service = c.fetchone()
    conn.close()

    await callback.answer()  # Подтверждаем нажатие
    
    await callback.message.edit_text(
        f"<b>📅 Выберите дату для записи на:</b>\n{service[0] if service else 'услугу'}",
        reply_markup=calendar_kb(int(year), int(month))
    )


@router.callback_query(F.data.startswith("date_"))
async def select_date(callback: CallbackQuery, state: FSMContext):
    print(f"[DEBUG] Получен callback date: {callback.data}")
    
    try:
        _, year, month, day = callback.data.split("_")
        print(f"[DEBUG] Разобрано: год={year}, месяц={month}, день={day}")
        
        date_str = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
        print(f"[DEBUG] Сформирована дата: {date_str}")

        data = await state.get_data()
        service_id = data.get("service_id")
        print(f"[DEBUG] service_id из state: {service_id}")
        
        if not service_id:
            await callback.answer("❌ Ошибка: услуга не выбрана", show_alert=True)
            print("[ERROR] service_id не найден в state")
            return
        
        await state.update_data(date=date_str, calendar_year=int(year), calendar_month=int(month))

        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT name FROM services WHERE id = ?", (service_id,))
        service = c.fetchone()
        conn.close()
        
        print(f"[DEBUG] Найдена услуга: {service}")
        
        if not service:
            await callback.answer("❌ Ошибка: услуга не найдена", show_alert=True)
            print(f"[ERROR] Услуга с ID {service_id} не найдена в БД")
            return

        date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        
        await callback.answer()  # Подтверждаем нажатие
        print("[DEBUG] Отправка ответа callback.answer()")
        
        await callback.message.edit_text(
            f"<b>🕐 Выберите время:</b>\n\n"
            f"Услуга: {service[0]}\n"
            f"Дата: {date_obj.strftime('%d.%m.%Y')}",
            reply_markup=time_slots_kb(date_str, service_id)
        )
        print("[DEBUG] Сообщение обновлено успешно")
        
    except Exception as e:
        print(f"[ERROR] Ошибка в select_date: {e}")
        import traceback
        traceback.print_exc()
        await callback.answer(f"❌ Произошла ошибка: {str(e)}", show_alert=True)


@router.callback_query(F.data.startswith("time_"))
async def select_time(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    date_str = parts[1]
    time_str = parts[2]

    data = await state.get_data()
    service_id = data.get("service_id")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name, price, duration FROM services WHERE id = ?", (service_id,))
    service = c.fetchone()
    conn.close()

    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    
    # Форматирование цены и длительности
    price_text = f"{service[1]}₽" if service[1] is not None else "цена не указана"
    duration_text = f"{service[2]} мин" if service[2] is not None else "длительность не указана"

    await callback.message.edit_text(
        f"<b>✅ Подтвердите запись:</b>\n\n"
        f"📋 Услуга: <b>{service[0]}</b>\n"
        f"📅 Дата: <b>{date_obj.strftime('%d.%m.%Y')}</b>\n"
        f"🕐 Время: <b>{time_str}</b>\n"
        f"⏱ Длительность: <b>{duration_text}</b>\n"
        f"💰 Стоимость: <b>{price_text}</b>",
        reply_markup=confirm_booking_kb(service_id, date_str, time_str)
    )


@router.callback_query(F.data.startswith("confirm_"))
async def confirm_booking(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    service_id = int(parts[1])
    date_str = parts[2]
    time_str = parts[3]

    conn = get_db()
    c = conn.cursor()

    # Проверяем, не занято ли время
    c.execute("""SELECT id FROM appointments 
                 WHERE date = ? AND time = ? AND status = 'active'""", (date_str, time_str))
    if c.fetchone():
        await callback.answer("❌ Это время уже занято!", show_alert=True)
        conn.close()
        return

    # Создаём запись
    c.execute("""INSERT INTO appointments (user_id, service_id, date, time)
                 VALUES (?, ?, ?, ?)""",
              (callback.from_user.id, service_id, date_str, time_str))

    c.execute("SELECT name FROM services WHERE id = ?", (service_id,))
    service = c.fetchone()

    conn.commit()
    conn.close()

    await state.clear()

    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    await callback.message.edit_text(
        f"🎉 <b>Вы успешно записаны!</b>\n\n"
        f"📋 Услуга: {service[0]}\n"
        f"📅 Дата: {date_obj.strftime('%d.%m.%Y')}\n"
        f"🕐 Время: {time_str}\n\n"
        f"Ждём вас! 💖"
    )

    # Уведомление админам
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"📢 <b>Новая запись!</b>\n\n"
                f"👤 {callback.from_user.full_name}\n"
                f"📋 {service[0]}\n"
                f"📅 {date_obj.strftime('%d.%m.%Y')} в {time_str}"
            )
        except:
            pass


@router.callback_query(F.data.startswith("cancel_"))
async def cancel_appointment(callback: CallbackQuery):
    appointment_id = int(callback.data.split("_")[1])

    conn = get_db()
    c = conn.cursor()
    
    # Получаем информацию о записи перед отменой
    c.execute("""SELECT a.date, a.time, s.name, u.full_name, u.phone, u.username
                 FROM appointments a
                 JOIN services s ON a.service_id = s.id
                 JOIN users u ON a.user_id = u.user_id
                 WHERE a.id = ? AND a.user_id = ?""",
              (appointment_id, callback.from_user.id))
    appointment_info = c.fetchone()
    
    c.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ? AND user_id = ?",
              (appointment_id, callback.from_user.id))
    c.execute("SELECT notifications FROM users WHERE user_id = ?", (callback.from_user.id,))
    result = c.fetchone()
    conn.commit()
    conn.close()

    # Отправляем уведомление всем администраторам
    if appointment_info:
        date_obj = datetime.strptime(appointment_info[0], "%Y-%m-%d")
        cancel_message = (
            f"❌ <b>Отмена записи!</b>\n\n"
            f"👤 <b>Клиент:</b> {appointment_info[3]}\n"
            f"📞 <b>Телефон:</b> {appointment_info[4] or 'не указан'}\n"
            f"👨‍💼 <b>Username:</b> @{appointment_info[5] or 'нет'}\n\n"
            f"📋 <b>Услуга:</b> {appointment_info[2]}\n"
            f"📅 <b>Дата:</b> {date_obj.strftime('%d.%m.%Y')}\n"
            f"🕐 <b>Время:</b> {appointment_info[1]}"
        )
        
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(admin_id, cancel_message)
            except:
                pass

    notifications = result[0] if result else 1
    await callback.answer("✅ Запись отменена")
    await show_profile_update(callback, notifications)


@router.callback_query(F.data == "back_services")
async def back_to_services(callback: CallbackQuery):
    await callback.message.edit_text(
        "<b>📅 Выберите услугу для записи:</b>",
        reply_markup=services_inline_kb(for_booking=True)
    )


@router.callback_query(F.data == "back_calendar")
async def back_to_calendar(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    year = data.get("calendar_year", datetime.now().year)
    month = data.get("calendar_month", datetime.now().month)

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name FROM services WHERE id = ?", (data.get("service_id"),))
    service = c.fetchone()
    conn.close()

    await callback.message.edit_text(
        f"<b>📅 Выберите дату для записи на:</b>\n{service[0] if service else 'услугу'}",
        reply_markup=calendar_kb(year, month)
    )


@router.callback_query(F.data == "back_main")
async def back_to_main(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("🏠 Возвращаемся в главное меню...")
    await callback.message.answer("Выберите действие:", reply_markup=main_menu_kb(callback.from_user.id))


@router.callback_query(F.data == "ignore")
async def ignore_callback(callback: CallbackQuery):
    await callback.answer()


# ==================== ADMIN HANDLERS ====================
@router.callback_query(F.data == "admin_add_service")
async def admin_add_service(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return

    await state.set_state(AdminStates.waiting_service_name)
    await callback.message.edit_text(
        "<b>➕ Добавление услуги</b>\n\n"
        "Введите название услуги:"
    )


@router.message(AdminStates.waiting_service_name)
async def process_service_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text)
    await state.set_state(AdminStates.waiting_service_desc)
    await message.answer("📝 Введите описание услуги:")


@router.message(AdminStates.waiting_service_desc)
async def process_service_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await state.set_state(AdminStates.waiting_service_price)
    await message.answer(
        "💰 Введите цену услуги (только число):\n\n"
        "Или отправьте 0 или '-' чтобы не указывать цену",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭ Пропустить (без цены)", callback_data="skip_price")]
        ])
    )


@router.callback_query(F.data == "skip_price")
async def skip_price(callback: CallbackQuery, state: FSMContext):
    """Пропуск указания цены"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    await state.update_data(price=None)
    await state.set_state(AdminStates.waiting_service_duration)
    await callback.message.edit_text(
        "⏱ Введите длительность услуги в минутах (например: 60):\n\n"
        "Или отправьте 0 или '-' чтобы не указывать длительность"
    )
    await callback.message.answer(
        "Или нажмите кнопку:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭ Пропустить (без длительности)", callback_data="skip_duration")]
        ])
    )


@router.message(AdminStates.waiting_service_price)
async def process_service_price(message: Message, state: FSMContext):
    text = message.text.strip()
    
    # Проверка на пропуск
    if text in ['0', '-', 'пропустить', 'skip']:
        await state.update_data(price=None)
        await state.set_state(AdminStates.waiting_service_duration)
        await message.answer(
            "⏱ Введите длительность услуги в минутах (например: 60):\n\n"
            "Или отправьте 0 или '-' чтобы не указывать длительность",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⏭ Пропустить (без длительности)", callback_data="skip_duration")]
            ])
        )
        return
    
    try:
        price = float(text)
        await state.update_data(price=price)
        await state.set_state(AdminStates.waiting_service_duration)
        await message.answer(
            "⏱ Введите длительность услуги в минутах (например: 60):\n\n"
            "Или отправьте 0 или '-' чтобы не указывать длительность",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⏭ Пропустить (без длительности)", callback_data="skip_duration")]
            ])
        )
    except ValueError:
        await message.answer("❌ Введите корректную цену (число) или 0 чтобы пропустить:")


@router.callback_query(F.data == "skip_duration")
async def skip_duration(callback: CallbackQuery, state: FSMContext):
    """Пропуск указания длительности"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    data = await state.get_data()
    
    conn = get_db()
    c = conn.cursor()
    
    # Сохраняем с NULL для длительности если не указана
    # NULL будет означать "длительность не указана" для клиента
    # Но для расчетов времени будет использоваться 60 минут по умолчанию
    c.execute("""INSERT INTO services (name, description, price, duration) 
                 VALUES (?, ?, ?, ?)""",
              (data['name'], data['description'], data.get('price'), None))
    
    service_id = c.lastrowid
    
    # Получаем пользователей с включенными уведомлениями
    c.execute("SELECT user_id FROM users WHERE notifications = 1")
    users_to_notify = c.fetchall()
    
    conn.commit()
    conn.close()
    
    await state.clear()
    
    # Формируем сообщение с учетом опциональных полей
    price_text = f"{data.get('price')}₽" if data.get('price') is not None else "не указана"
    
    await callback.message.edit_text(
        f"✅ Услуга <b>«{data['name']}»</b> успешно добавлена!\n\n"
        f"💰 Цена: {price_text}\n"
        f"⏱ Длительность: не указана"
    )
    await callback.message.answer(
        "Вы вернулись в главное меню",
        reply_markup=main_menu_kb(callback.from_user.id)
    )
    
    # Рассылаем уведомления
    notified = 0
    for (user_id,) in users_to_notify:
        try:
            notif_text = f"🆕 <b>Новая услуга!</b>\n\n📋 <b>{data['name']}</b>\n📝 {data['description']}\n"
            if data.get('price') is not None:
                notif_text += f"💰 {data.get('price')}₽\n"
            notif_text += "\nЗаписывайтесь прямо сейчас! 👇"
            
            await bot.send_message(
                user_id,
                notif_text,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📅 Записаться",
                                          callback_data=f"book_service_{service_id}")]
                ])
            )
            notified += 1
        except:
            pass
    
    if notified > 0:
        await callback.message.answer(f"📢 Уведомление отправлено {notified} пользователям")


@router.message(AdminStates.waiting_service_duration)
async def process_service_duration(message: Message, state: FSMContext):
    text = message.text.strip()
    data = await state.get_data()
    
    # Проверка на пропуск
    if text in ['0', '-', 'пропустить', 'skip']:
        duration = None  # NULL = длительность не указана
    else:
        try:
            duration = int(text)
        except ValueError:
            await message.answer("❌ Введите корректную длительность (целое число в минутах) или 0 чтобы пропустить:")
            return

    conn = get_db()
    c = conn.cursor()
    c.execute("""INSERT INTO services (name, description, price, duration) 
                 VALUES (?, ?, ?, ?)""",
              (data['name'], data['description'], data.get('price'), duration))

    service_id = c.lastrowid

    # Получаем пользователей с включенными уведомлениями
    c.execute("SELECT user_id FROM users WHERE notifications = 1")
    users_to_notify = c.fetchall()

    conn.commit()
    conn.close()

    await state.clear()
    
    # Формируем сообщение с учетом опциональных полей
    price_text = f"{data.get('price')}₽" if data.get('price') is not None else "не указана"
    duration_text = f"{duration} мин" if duration is not None else "не указана"
    
    await message.answer(
        f"✅ Услуга <b>«{data['name']}»</b> успешно добавлена!\n\n"
        f"💰 Цена: {price_text}\n"
        f"⏱ Длительность: {duration_text}",
        reply_markup=main_menu_kb(message.from_user.id)
    )

    # Рассылаем уведомления
    notified = 0
    for (user_id,) in users_to_notify:
        try:
            notif_text = f"🆕 <b>Новая услуга!</b>\n\n📋 <b>{data['name']}</b>\n📝 {data['description']}\n"
            
            # Формируем строку с ценой и длительностью
            info_parts = []
            if data.get('price') is not None:
                info_parts.append(f"💰 {data.get('price')}₽")
            if duration is not None:
                info_parts.append(f"⏱ {duration} мин")
            
            if info_parts:
                notif_text += " | ".join(info_parts) + "\n"
            
            notif_text += "\nЗаписывайтесь прямо сейчас! 👇"
            
            await bot.send_message(
                user_id,
                notif_text,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📅 Записаться",
                                          callback_data=f"book_service_{service_id}")]
                ])
            )
            notified += 1
        except:
            pass

    if notified > 0:
        await message.answer(f"📢 Уведомление отправлено {notified} пользователям")


@router.callback_query(F.data == "admin_edit_services")
async def admin_edit_services(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, name, price FROM services")
    services = c.fetchall()
    conn.close()

    if not services:
        await callback.answer("Нет услуг для редактирования", show_alert=True)
        return

    buttons = []
    for s in services:
        buttons.append([InlineKeyboardButton(
            text=f"🗑 {s[1]} — {s[2]}₽",
            callback_data=f"delete_service_{s[0]}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])

    await callback.message.edit_text(
        "<b>📝 Управление услугами</b>\n\nНажмите на услугу для удаления:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@router.callback_query(F.data.startswith("delete_service_"))
async def delete_service(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    service_id = int(callback.data.split("_")[2])

    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM services WHERE id = ?", (service_id,))
    conn.commit()
    conn.close()

    await callback.answer("✅ Услуга удалена")
    await admin_edit_services(callback)


@router.callback_query(F.data == "admin_appointments")
async def admin_all_appointments(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    conn = get_db()
    c = conn.cursor()
    c.execute("""SELECT a.id, u.full_name, u.phone, s.name, a.date, a.time, a.status
                 FROM appointments a
                 JOIN users u ON a.user_id = u.user_id
                 JOIN services s ON a.service_id = s.id
                 WHERE a.status = 'active' AND a.date >= date('now')
                 ORDER BY a.date, a.time
                 LIMIT 20""")
    appointments = c.fetchall()
    conn.close()

    if not appointments:
        await callback.message.edit_text(
            "📊 Нет активных записей.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
            ])
        )
        return

    text = "<b>📊 Все записи:</b>\n\n"
    for a in appointments:
        date_obj = datetime.strptime(a[4], "%Y-%m-%d")
        text += f"👤 {a[1]} | 📞 {a[2] or 'нет'}\n"
        text += f"   📋 {a[3]}\n"
        text += f"   📅 {date_obj.strftime('%d.%m.%Y')} в {a[5]}\n\n"

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
        ])
    )


@router.callback_query(F.data == "admin_today")
async def admin_today_appointments(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    today = datetime.now().strftime("%Y-%m-%d")

    conn = get_db()
    c = conn.cursor()
    c.execute("""SELECT a.id, u.full_name, u.phone, s.name, a.time
                 FROM appointments a
                 JOIN users u ON a.user_id = u.user_id
                 JOIN services s ON a.service_id = s.id
                 WHERE a.date = ? AND a.status = 'active'
                 ORDER BY a.time""", (today,))
    appointments = c.fetchall()
    conn.close()

    if not appointments:
        await callback.message.edit_text(
            "📆 На сегодня записей нет.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
            ])
        )
        return

    text = f"<b>📆 Записи на сегодня ({datetime.now().strftime('%d.%m.%Y')}):</b>\n\n"
    for a in appointments:
        text += f"🕐 <b>{a[4]}</b> — {a[3]}\n"
        text += f"   👤 {a[1]} | 📞 {a[2] or 'нет'}\n\n"

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
        ])
    )


@router.callback_query(F.data == "admin_hours")
async def admin_work_hours(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT day_of_week, start_time, end_time, is_working FROM work_hours ORDER BY day_of_week")
    hours = c.fetchall()
    conn.close()

    days = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

    text = "<b>⚙️ Рабочие часы:</b>\n\n"
    buttons = []

    for h in hours:
        status = f"{h[1]}-{h[2]}" if h[3] else "Выходной"
        text += f"{days[h[0]]}: {status}\n"
        
        # Кнопка для включения/выключения дня
        btn_text = f"{'🟢' if h[3] else '🔴'} {days[h[0]]}"
        buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"toggle_day_{h[0]}")])
        
        # Кнопка для редактирования времени (только для рабочих дней)
        if h[3]:
            buttons.append([
                InlineKeyboardButton(text=f"⏰ Изменить время ({h[1]}-{h[2]})", 
                                   callback_data=f"edit_hours_{h[0]}")
            ])

    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])

    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(F.data.startswith("edit_hours_"))
async def edit_work_hours(callback: CallbackQuery, state: FSMContext):
    """Начало редактирования рабочих часов для конкретного дня"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    day = int(callback.data.split("_")[2])
    days = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    
    await state.update_data(editing_day=day)
    await state.set_state(AdminStates.waiting_work_start_time)
    
    await callback.message.edit_text(
        f"⏰ <b>Редактирование рабочих часов</b>\n\n"
        f"День: <b>{days[day]}</b>\n\n"
        f"Введите время начала работы в формате ЧЧ:ММ\n"
        f"Например: 09:00",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_hours")]
        ])
    )


@router.message(AdminStates.waiting_work_start_time)
async def process_work_start_time(message: Message, state: FSMContext):
    """Обработка времени начала работы"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    time_str = message.text.strip()
    
    # Валидация формата времени
    try:
        datetime.strptime(time_str, "%H:%M")
    except ValueError:
        await message.answer(
            "❌ Неверный формат времени!\n\n"
            "Введите время в формате ЧЧ:ММ (например: 09:00):"
        )
        return
    
    await state.update_data(start_time=time_str)
    await state.set_state(AdminStates.waiting_work_end_time)
    
    await message.answer(
        f"✅ Время начала: <b>{time_str}</b>\n\n"
        f"Теперь введите время окончания работы в формате ЧЧ:ММ\n"
        f"Например: 18:00"
    )


@router.message(AdminStates.waiting_work_end_time)
async def process_work_end_time(message: Message, state: FSMContext):
    """Обработка времени окончания работы"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    time_str = message.text.strip()
    
    # Валидация формата времени
    try:
        end_time = datetime.strptime(time_str, "%H:%M")
    except ValueError:
        await message.answer(
            "❌ Неверный формат времени!\n\n"
            "Введите время в формате ЧЧ:ММ (например: 18:00):"
        )
        return
    
    data = await state.get_data()
    start_time = data.get('start_time')
    day = data.get('editing_day')
    
    # Проверка что время окончания позже времени начала
    start_dt = datetime.strptime(start_time, "%H:%M")
    if end_time <= start_dt:
        await message.answer(
            "❌ Время окончания должно быть позже времени начала!\n\n"
            "Введите время окончания заново:"
        )
        return
    
    # Сохраняем в базу данных
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE work_hours SET start_time = ?, end_time = ? WHERE day_of_week = ?",
              (start_time, time_str, day))
    conn.commit()
    conn.close()
    
    days = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    
    await state.clear()
    await message.answer(
        f"✅ <b>Рабочие часы обновлены!</b>\n\n"
        f"День: {days[day]}\n"
        f"Время: {start_time} - {time_str}",
        reply_markup=main_menu_kb(message.from_user.id)
    )


@router.callback_query(F.data.startswith("toggle_day_"))
async def toggle_work_day(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return

    day = int(callback.data.split("_")[2])

    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE work_hours SET is_working = NOT is_working WHERE day_of_week = ?", (day,))
    conn.commit()
    conn.close()

    await admin_work_hours(callback)


@router.callback_query(F.data == "admin_back")
async def admin_back(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return
    await callback.message.edit_text(
        "<b>🔐 Админ-панель</b>\n\nВыберите действие:",
        reply_markup=admin_menu_kb()
    )


# ==================== GDPR CONSENT HANDLERS ====================
@router.callback_query(F.data == "gdpr_accept")
async def gdpr_accept(callback: CallbackQuery):
    """Обработка согласия на обработку персональных данных"""
    user_id = callback.from_user.id
    
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE users SET gdpr_consent = 1 WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    
    await callback.answer("✅ Согласие принято")
    
    # Сразу переходим к записи
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT phone FROM users WHERE user_id = ?", (callback.from_user.id,))
    user = c.fetchone()
    conn.close()

    if not user or not user[0]:
        await callback.message.edit_text(
            "📱 Для записи нам нужен ваш номер телефона.\n"
            "Нажмите кнопку ниже:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📱 Отправить номер", callback_data="request_phone")]
            ])
        )
    else:
        await callback.message.edit_text(
            "<b>📅 Выберите услугу для записи:</b>",
            reply_markup=services_inline_kb(for_booking=True)
        )


@router.callback_query(F.data == "request_phone")
async def request_phone_button(callback: CallbackQuery, state: FSMContext):
    """Запрос номера телефона через кнопку"""
    await state.set_state(UserStates.waiting_phone)
    await callback.message.answer(
        "Отправьте свой номер телефона:",
        reply_markup=phone_kb()
    )


@router.callback_query(F.data == "start_booking_after_gdpr")
async def start_booking_after_gdpr(callback: CallbackQuery, state: FSMContext):
    """Запуск процесса записи после принятия согласия"""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT phone FROM users WHERE user_id = ?", (callback.from_user.id,))
    user = c.fetchone()
    conn.close()

    if not user or not user[0]:
        await state.set_state(UserStates.waiting_phone)
        await callback.message.edit_text(
            "📱 Для записи нам нужен ваш номер телефона.\n"
            "Нажмите кнопку ниже:"
        )
        await callback.message.answer(
            "Отправьте свой номер:",
            reply_markup=phone_kb()
        )
        return

    await callback.message.edit_text(
        "<b>📅 Выберите услугу для записи:</b>",
        reply_markup=services_inline_kb(for_booking=True)
    )


# ==================== SOCIAL NETWORKS HANDLERS ====================
@router.message(F.text == "🌐 Наши соцсети")
async def show_social_networks(message: Message):
    """Показывает все социальные сети салона"""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT platform, url FROM social_links WHERE is_active = 1 ORDER BY id")
    links = c.fetchall()
    conn.close()
    
    if not links:
        await message.answer(
            "📱 <b>Наши контакты:</b>\n\n"
            "Информация о социальных сетях скоро появится!",
            reply_markup=main_menu_kb(message.from_user.id)
        )
        return
    
    # Эмодзи для разных платформ
    platform_emoji = {
        "telegram": "✈️",
        "instagram": "📸",
        "vkontakte": "🎵",
        "whatsapp": "💬",
        "website": "🌐",
        "youtube": "📺",
        "facebook": "👥",
        "tiktok": "🎬"
    }
    
    text = "🌐 <b>Мы в социальных сетях:</b>\n\n"
    buttons = []
    
    for platform, url in links:
        emoji = platform_emoji.get(platform.lower(), "🔗")
        platform_name = platform.capitalize()
        if platform.lower() == "vkontakte":
            platform_name = "ВКонтакте"
        elif platform.lower() == "telegram":
            platform_name = "Telegram канал"
        elif platform.lower() == "whatsapp":
            platform_name = "WhatsApp"
        elif platform.lower() == "website":
            platform_name = "Наш сайт"
        
        text += f"{emoji} {platform_name}\n"
        buttons.append([InlineKeyboardButton(text=f"{emoji} {platform_name}", url=url)])
    
    text += "\nПодписывайтесь и следите за новостями! 🎉"
    
    await message.answer(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


# ==================== ADMIN SOCIAL NETWORKS HANDLERS ====================
class SocialStates(StatesGroup):
    waiting_platform = State()
    waiting_url = State()


@router.callback_query(F.data == "admin_social")
async def admin_social_menu(callback: CallbackQuery):
    """Меню управления социальными сетями"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT platform, url, is_active FROM social_links ORDER BY id")
    links = c.fetchall()
    conn.close()
    
    text = "<b>🌐 Управление социальными сетями</b>\n\n"
    
    if links:
        text += "<b>Текущие ссылки:</b>\n\n"
        for platform, url, is_active in links:
            status = "✅" if is_active else "❌"
            text += f"{status} {platform.capitalize()}: {url[:50]}...\n"
        text += "\n"
    else:
        text += "Социальные сети еще не добавлены.\n\n"
    
    text += "Выберите действие:"
    
    buttons = [
        [InlineKeyboardButton(text="➕ Добавить соцсеть", callback_data="social_add")],
    ]
    
    if links:
        buttons.append([InlineKeyboardButton(text="🗑 Удалить соцсеть", callback_data="social_delete")])
    
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])
    
    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@router.callback_query(F.data == "social_add")
async def social_add_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления социальной сети"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    await state.set_state(SocialStates.waiting_platform)
    
    platforms = [
        ["Telegram", "Instagram"],
        ["VKontakte", "WhatsApp"],
        ["Website", "YouTube"],
        ["Facebook", "TikTok"]
    ]
    
    buttons = []
    for row in platforms:
        buttons.append([
            InlineKeyboardButton(text=p, callback_data=f"platform_{p.lower()}")
            for p in row
        ])
    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="admin_social")])
    
    await callback.message.edit_text(
        "📱 <b>Выберите платформу:</b>\n\n"
        "Или отправьте название своей платформы текстом.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@router.callback_query(F.data.startswith("platform_"))
async def social_platform_selected(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора платформы"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    platform = callback.data.split("_", 1)[1]
    await state.update_data(platform=platform)
    await state.set_state(SocialStates.waiting_url)
    
    await callback.message.edit_text(
        f"🔗 <b>Отправьте ссылку для {platform.capitalize()}:</b>\n\n"
        f"Например: https://t.me/your_channel",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_social")]
        ])
    )


@router.message(SocialStates.waiting_platform)
async def social_platform_text(message: Message, state: FSMContext):
    """Получение названия платформы текстом"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    platform = message.text.strip().lower()
    await state.update_data(platform=platform)
    await state.set_state(SocialStates.waiting_url)
    
    await message.answer(
        f"🔗 <b>Отправьте ссылку для {platform.capitalize()}:</b>\n\n"
        f"Например: https://example.com"
    )


@router.message(SocialStates.waiting_url)
async def social_url_received(message: Message, state: FSMContext):
    """Получение URL и сохранение соцсети"""
    if message.from_user.id not in ADMIN_IDS:
        return
    
    url = message.text.strip()
    data = await state.get_data()
    platform = data.get('platform', 'unknown')
    
    # Простая валидация URL
    if not (url.startswith('http://') or url.startswith('https://')):
        await message.answer(
            "❌ Неверный формат ссылки!\n\n"
            "Ссылка должна начинаться с http:// или https://\n"
            "Попробуйте еще раз:"
        )
        return
    
    conn = get_db()
    c = conn.cursor()
    
    # Проверяем, существует ли уже такая платформа
    c.execute("SELECT id FROM social_links WHERE platform = ?", (platform,))
    existing = c.fetchone()
    
    if existing:
        # Обновляем существующую
        c.execute("UPDATE social_links SET url = ?, is_active = 1 WHERE platform = ?", (url, platform))
        action = "обновлена"
    else:
        # Добавляем новую
        c.execute("INSERT INTO social_links (platform, url, is_active) VALUES (?, ?, 1)", (platform, url))
        action = "добавлена"
    
    conn.commit()
    conn.close()
    
    await state.clear()
    await message.answer(
        f"✅ <b>Социальная сеть {action}!</b>\n\n"
        f"📱 {platform.capitalize()}\n"
        f"🔗 {url}",
        reply_markup=main_menu_kb(message.from_user.id)
    )


@router.callback_query(F.data == "social_delete")
async def social_delete_menu(callback: CallbackQuery):
    """Меню удаления социальных сетей"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, platform FROM social_links ORDER BY id")
    links = c.fetchall()
    conn.close()
    
    if not links:
        await callback.answer("Нет социальных сетей для удаления", show_alert=True)
        return
    
    buttons = []
    for link_id, platform in links:
        buttons.append([
            InlineKeyboardButton(
                text=f"🗑 {platform.capitalize()}",
                callback_data=f"delete_social_{link_id}"
            )
        ])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_social")])
    
    await callback.message.edit_text(
        "<b>🗑 Удаление социальных сетей</b>\n\n"
        "Выберите соцсеть для удаления:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@router.callback_query(F.data.startswith("delete_social_"))
async def social_delete_confirm(callback: CallbackQuery):
    """Удаление социальной сети"""
    if callback.from_user.id not in ADMIN_IDS:
        return
    
    link_id = int(callback.data.split("_")[2])
    
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM social_links WHERE id = ?", (link_id,))
    conn.commit()
    conn.close()
    
    await callback.answer("✅ Социальная сеть удалена")
    await admin_social_menu(callback)


# ==================== MAIN ====================
async def main():
    init_db()
    dp.include_router(router)

    print("🤖 Бот запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())