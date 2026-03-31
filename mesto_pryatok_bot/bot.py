import asyncio
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    Contact,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "leads.db"


class LeadForm(StatesGroup):
    waiting_phone = State()
    waiting_role = State()
    waiting_budget = State()
    waiting_city = State()


@dataclass
class Settings:
    bot_token: str
    admin_chat_id: Optional[int]
    checklist_path: Optional[str]
    checklist_link: Optional[str]
    presentation_url: str
    owner_video_url: Optional[str]
    finmodel_path: Optional[str]
    finmodel_link: Optional[str]
    price_text: str


ROLE_OPTIONS = {
    "role_beginner": "Начинающий без опыта",
    "role_business": "Действующий предприниматель",
    "role_idea": "Ищу идею для старта",
}

BUDGET_OPTIONS = {
    "budget_2": "До 2 млн ₽",
    "budget_2_5": "От 2 до 5 млн ₽",
    "budget_5": "Более 5 млн ₽",
}

ACTION_LABELS = {
    "cta_finmodel": "Запросил финансовую модель",
    "cta_price": "Запросил цену",
    "cta_contact": "Запросил звонок",
}

WELCOME_TEXT = (
    "Привет, меня зовут Михаил Воробьев. Я основатель франшизы экшен-игр и квестов «Место Пряток». "
    "Уже больше десяти лет строю бизнес и развиваюсь в event-индустрии, организации праздников и квестов.\n\n"
    "На данный момент у меня 3 собственных филиала и 11 франчайзи-партнёров в разных городах России.\n\n"
    "Спасибо, что подписались. Буду делиться здесь полезностями в сфере бизнеса."
)

OFFER_TEXT = (
    "Готов подарить тебе чек-лист «Как открыть бизнес с нуля» — пошаговую схему от идеи до первой прибыли.\n\n"
    "<i>Продолжая взаимодействовать с ботом, вы даёте согласие на обработку персональных данных.</i>"
)

PHONE_REQUEST_TEXT = (
    "📱 Напишите ваш номер телефона: нажмите на кнопку ниже, чтобы поделиться контактом, "
    "или введите номер вручную в корректном формате."
)

CHECKLIST_PREVIEW_TEXT = (
    "✅ После ответов я сразу пришлю твой персональный чек-лист.\n\n"
    "🎁 Чек-лист включает:\n"
    "▸ 10 шагов открытия бизнеса\n"
    "▸ Ошибки 90% новичков\n"
    "▸ Список первых действий"
)

ASK_ROLE_TEXT = "Кто ты сейчас?"
ASK_BUDGET_TEXT = "Какой бюджет планируешь на старт?"
ASK_CITY_TEXT = "В каком городе планируешь открыть локацию?"

CTA_INTRO_TEXT = (
    "После просмотра презентации перед вами откроются 3 варианта действий:\n\n"
    "1️⃣ Узнать, какие доходы, расходы и прибыль у города со схожей численностью населения, и получить готовую финмодель.\n"
    "2️⃣ Запросить цену.\n"
    "3️⃣ Назначить звонок с нашим менеджером, чтобы обсудить всё подробно.\n\n"
    "👇 Чтобы выбрать любой из вариантов, нажмите на кнопку снизу."
)


def load_settings() -> Settings:
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        raise RuntimeError("Не задан BOT_TOKEN в переменных окружения")

    admin_chat_raw = os.getenv("ADMIN_CHAT_ID", "").strip()
    admin_chat_id = int(admin_chat_raw) if admin_chat_raw else None

    return Settings(
        bot_token=bot_token,
        admin_chat_id=admin_chat_id,
        checklist_path=os.getenv("CHECKLIST_PATH", "").strip() or None,
        checklist_link=os.getenv("CHECKLIST_LINK", "").strip() or None,
        presentation_url=os.getenv(
            "PRESENTATION_URL",
            "https://docs.google.com/presentation/d/18Hk7J_NIf0zJrAl4BhtIv8fQbVWp6wXt/edit?slide=id.p3#slide=id.p3",
        ).strip(),
        owner_video_url=os.getenv("OWNER_VIDEO_URL", "").strip() or None,
        finmodel_path=os.getenv("FINMODEL_PATH", "").strip() or None,
        finmodel_link=os.getenv("FINMODEL_LINK", "").strip() or None,
        price_text=os.getenv(
            "PRICE_TEXT",
            "Стоимость франшизы рассчитывается индивидуально. Нажмите «Свяжитесь со мной», и менеджер пришлёт все детали.",
        ).strip(),
    )


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                username TEXT,
                full_name TEXT,
                phone TEXT NOT NULL,
                role TEXT,
                budget TEXT,
                city TEXT,
                action TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def upsert_lead(
    telegram_id: int,
    username: Optional[str],
    full_name: Optional[str],
    phone: str,
    role: Optional[str] = None,
    budget: Optional[str] = None,
    city: Optional[str] = None,
    action: Optional[str] = None,
) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM leads WHERE telegram_id = ? ORDER BY id DESC LIMIT 1", (telegram_id,))
        row = cur.fetchone()
        if row:
            cur.execute(
                """
                UPDATE leads
                SET username = ?, full_name = ?, phone = ?,
                    role = COALESCE(?, role),
                    budget = COALESCE(?, budget),
                    city = COALESCE(?, city),
                    action = COALESCE(?, action)
                WHERE id = ?
                """,
                (username, full_name, phone, role, budget, city, action, row[0]),
            )
        else:
            cur.execute(
                """
                INSERT INTO leads (telegram_id, username, full_name, phone, role, budget, city, action)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (telegram_id, username, full_name, phone, role, budget, city, action),
            )
        conn.commit()


def save_action(telegram_id: int, action: str) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE leads SET action = ? WHERE id = (SELECT id FROM leads WHERE telegram_id = ? ORDER BY id DESC LIMIT 1)",
            (action, telegram_id),
        )
        conn.commit()


def get_latest_lead(telegram_id: int) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM leads WHERE telegram_id = ? ORDER BY id DESC LIMIT 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else {}


def normalize_phone(phone: str) -> Optional[str]:
    cleaned = re.sub(r"[^\d+]", "", phone.strip())
    digits = re.sub(r"\D", "", cleaned)

    if len(digits) == 11 and digits.startswith("8"):
        return "+7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return "+" + digits
    if cleaned.startswith("+") and 10 <= len(digits) <= 15:
        return "+" + digits
    if 10 <= len(digits) <= 15:
        return "+" + digits
    return None


def phone_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📲 Отправить номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
        selective=True,
    )


def role_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Начинающий без опыта", callback_data="role_beginner")],
            [InlineKeyboardButton(text="Действующий предприниматель", callback_data="role_business")],
            [InlineKeyboardButton(text="Ищу идею для старта", callback_data="role_idea")],
        ]
    )


def budget_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="До 2 млн ₽", callback_data="budget_2")],
            [InlineKeyboardButton(text="От 2 до 5 млн ₽", callback_data="budget_2_5")],
            [InlineKeyboardButton(text="Более 5 млн ₽", callback_data="budget_5")],
        ]
    )


def gift_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🎁 Забрать подарок", callback_data="get_gift")]]
    )


def cta_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Пришлите финансовую модель", callback_data="cta_finmodel")],
            [InlineKeyboardButton(text="💰 Напишите цену", callback_data="cta_price")],
            [InlineKeyboardButton(text="📞 Свяжитесь со мной", callback_data="cta_contact")],
        ]
    )


async def notify_admin(bot: Bot, settings: Settings, text: str) -> None:
    if not settings.admin_chat_id:
        return
    try:
        await bot.send_message(settings.admin_chat_id, text)
    except Exception as exc:
        logger.exception("Не удалось отправить уведомление админу: %s", exc)


async def send_checklist(message: Message, settings: Settings) -> None:
    if settings.checklist_path and Path(settings.checklist_path).exists():
        await message.answer_document(FSInputFile(settings.checklist_path), caption="Ваш чек-лист 🎁")
        return
    if settings.checklist_link:
        await message.answer(f"Ваш чек-лист 🎁\n{settings.checklist_link}")
        return
    await message.answer("Чек-лист пока не подключён. Укажите CHECKLIST_PATH или CHECKLIST_LINK.")


async def send_finmodel(message: Message, settings: Settings) -> None:
    if settings.finmodel_path and Path(settings.finmodel_path).exists():
        await message.answer_document(FSInputFile(settings.finmodel_path), caption="Готовая финансовая модель 📊")
        return
    if settings.finmodel_link:
        await message.answer(f"Готовая финансовая модель 📊\n{settings.finmodel_link}")
        return
    await message.answer("Финансовая модель пока не подключена. Укажите FINMODEL_PATH или FINMODEL_LINK.")


async def send_after_gift_flow(message: Message, settings: Settings) -> None:
    first_name = message.from_user.first_name if message.from_user else "друг"
    await message.answer(
        f"🤝 Рад знакомству, {first_name}!\n\n"
        "🙌 В сети «Место Пряток» уже 14 локаций.\n"
        "Уверен, вам понравится в нашей компании!\n\n"
        "👇 Ниже вы найдете подробную презентацию с информацией о нашей компании.\n\n"
        f"👉 Презентация франшизы:\n{settings.presentation_url}"
    )

    if settings.owner_video_url:
        await message.answer(
            "Видео от собственника:\n"
            "Коротко о фишках, сильных сторонах продукта и почему это работает.\n\n"
            f"{settings.owner_video_url}"
        )
    else:
        await message.answer(
            "Видео от собственника:\n"
            "Здесь можно добавить ссылку на видео с коротким рассказом о фишках и сильных сторонах продукта."
        )

    await message.answer(CTA_INTRO_TEXT, reply_markup=cta_keyboard())


async def start_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(WELCOME_TEXT)
    await message.answer(OFFER_TEXT)
    await message.answer(PHONE_REQUEST_TEXT, reply_markup=phone_keyboard())
    await state.set_state(LeadForm.waiting_phone)


def lead_summary(data: dict, user: Message | CallbackQuery) -> str:
    user_obj = user.from_user
    username = user_obj.username if user_obj and user_obj.username else "-"
    return (
        "🔥 Новый лид\n\n"
        f"Имя: {user_obj.full_name if user_obj else '-'}\n"
        f"Username: @{username}\n"
        f"Telegram ID: {user_obj.id if user_obj else '-'}\n"
        f"Телефон: {data.get('phone', '-')}\n"
        f"Статус: {data.get('role', '-')}\n"
        f"Бюджет: {data.get('budget', '-')}\n"
        f"Город: {data.get('city', '-')}\n"
        f"Действие: {data.get('action', '-')}"
    )


async def handle_phone_value(message: Message, state: FSMContext, phone_input: str) -> None:
    phone = normalize_phone(phone_input)
    if not phone:
        await message.answer(
            "Не удалось распознать номер. Отправьте его в формате +79991234567 или нажмите кнопку отправки контакта."
        )
        return

    await state.update_data(phone=phone)
    upsert_lead(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
        phone=phone,
    )

    await message.answer(CHECKLIST_PREVIEW_TEXT, reply_markup=ReplyKeyboardRemove())
    await message.answer(ASK_ROLE_TEXT, reply_markup=role_keyboard())
    await state.set_state(LeadForm.waiting_role)


async def on_start(message: Message, state: FSMContext) -> None:
    await start_flow(message, state)


async def on_contact(message: Message, state: FSMContext) -> None:
    if await state.get_state() != LeadForm.waiting_phone.state:
        return
    contact: Contact = message.contact
    await handle_phone_value(message, state, contact.phone_number)


async def on_phone_text(message: Message, state: FSMContext) -> None:
    if await state.get_state() != LeadForm.waiting_phone.state:
        return
    await handle_phone_value(message, state, message.text or "")


async def on_role(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != LeadForm.waiting_role.state:
        await callback.answer()
        return

    role = ROLE_OPTIONS.get(callback.data)
    await state.update_data(role=role)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(f"Выбрано: {role}")
    await callback.message.answer(ASK_BUDGET_TEXT, reply_markup=budget_keyboard())
    await state.set_state(LeadForm.waiting_budget)
    await callback.answer()


async def on_budget(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != LeadForm.waiting_budget.state:
        await callback.answer()
        return

    budget = BUDGET_OPTIONS.get(callback.data)
    await state.update_data(budget=budget)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(f"Выбрано: {budget}")
    await callback.message.answer(ASK_CITY_TEXT)
    await state.set_state(LeadForm.waiting_city)
    await callback.answer()


async def on_city(message: Message, state: FSMContext, bot: Bot, settings: Settings) -> None:
    if await state.get_state() != LeadForm.waiting_city.state:
        return

    city = (message.text or "").strip()
    if len(city) < 2:
        await message.answer("Введите, пожалуйста, корректное название города.")
        return

    await state.update_data(city=city)
    data = await state.get_data()

    upsert_lead(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
        phone=data["phone"],
        role=data.get("role"),
        budget=data.get("budget"),
        city=city,
    )

    full_data = data | {"city": city}
    await notify_admin(bot, settings, lead_summary(full_data, message))
    await message.answer("Спасибо! Всё записал.", reply_markup=gift_keyboard())
    await state.clear()


async def on_get_gift(callback: CallbackQuery, settings: Settings) -> None:
    await callback.answer()
    await send_checklist(callback.message, settings)
    await send_after_gift_flow(callback.message, settings)


async def handle_cta(callback: CallbackQuery, bot: Bot, settings: Settings) -> None:
    action = ACTION_LABELS[callback.data]
    save_action(callback.from_user.id, action)
    lead = get_latest_lead(callback.from_user.id)
    lead["action"] = action
    await notify_admin(bot, settings, lead_summary(lead, callback))

    if callback.data == "cta_finmodel":
        await send_finmodel(callback.message, settings)
        await callback.message.answer("Если хотите, следующим сообщением могу также передать ваш запрос менеджеру.")
    elif callback.data == "cta_price":
        await callback.message.answer(f"💰 {settings.price_text}")
    elif callback.data == "cta_contact":
        await callback.message.answer("📞 Отлично! Менеджер свяжется с вами в ближайшее время.")

    await callback.answer()


async def on_fallback(message: Message) -> None:
    await message.answer("Напишите /start, чтобы начать заново, или используйте кнопки бота.")


async def main() -> None:
    settings = load_settings()
    init_db()

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())

    async def city_wrapper(message: Message, state: FSMContext) -> None:
        await on_city(message, state, bot, settings)

    async def get_gift_wrapper(callback: CallbackQuery) -> None:
        await on_get_gift(callback, settings)

    async def cta_wrapper(callback: CallbackQuery) -> None:
        await handle_cta(callback, bot, settings)

    dp.message.register(on_start, CommandStart())
    dp.message.register(on_contact, F.contact)
    dp.message.register(on_phone_text, LeadForm.waiting_phone)
    dp.callback_query.register(on_role, F.data.in_(ROLE_OPTIONS.keys()))
    dp.callback_query.register(on_budget, F.data.in_(BUDGET_OPTIONS.keys()))
    dp.message.register(city_wrapper, LeadForm.waiting_city)
    dp.callback_query.register(get_gift_wrapper, F.data == "get_gift")
    dp.callback_query.register(cta_wrapper, F.data.in_(ACTION_LABELS.keys()))
    dp.message.register(on_fallback)

    logger.info("Бот запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")
