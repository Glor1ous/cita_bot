# telegram_bot.py
import asyncio

import aiomysql
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from datetime import datetime, date
from typing import List, Dict, Optional
from loguru import logger

from config import config
from models import Lot, ClientData, LotConfig, LotStatus, PaymentStatus
from database import DatabaseManager
from lot_manager import LotManager
from excel_reporter import ExcelReporter



class LotCreationStates(StatesGroup):
    procedure = State()
    province = State()
    office = State()
    first_name = State()
    last_name = State()
    nie = State()
    birth_year = State()
    tie_expiry = State()
    document_number = State()
    date_range_start = State()
    date_range_end = State()
    phone = State()
    email = State()
    confirmation = State()


class TelegramBot:
    def __init__(self, db: DatabaseManager, lot_manager: LotManager):
        self.bot = Bot(token=config.TELEGRAM_TOKEN)
        self.dp = Dispatcher(storage=MemoryStorage())
        self.db = db
        self.lot_manager = lot_manager
        self.excel_reporter = ExcelReporter(db)

        # Procedures mapping
        self.procedures = {
            "policia_extranjeria": "POLICÍA - EXTRANJERÍA",
            "tie_first_time": "EXPEDICIÓN DE TARJETA DE IDENTIDAD DE EXTRANJERO (TIE) (PRIMERA VEZ)",
            "tie_renewal": "EXPEDICIÓN DE TARJETA DE IDENTIDAD DE EXTRANJERO (TIE) (RENOVACIÓN)",
            "nie_first_time": "ASIGNACIÓN DE NÚMERO DE IDENTIDAD DE EXTRANJERO (NIE) (PRIMERA VEZ)",
            "nie_renewal": "ASIGNACIÓN DE NÚMERO DE IDENTIDAD DE EXTRANJERO (NIE) (RENOVACIÓN)"
        }

        # Spanish provinces
        self.provinces = [
            "ALBACETE", "ALICANTE", "ALMERÍA", "ARABA", "ASTURIAS", "ÁVILA",
            "BADAJOZ", "BARCELONA", "BURGOS", "CÁCERES", "CÁDIZ", "CANTABRIA",
            "CASTELLÓN", "CEUTA", "CIUDAD REAL", "CÓRDOBA", "CUENCA", "GIRONA",
            "GRANADA", "GUADALAJARA", "GIPUZKOA", "HUELVA", "HUESCA", "JAÉN",
            "LA CORUÑA", "LA RIOJA", "LAS PALMAS", "LEÓN", "LLEIDA", "LUGO",
            "MADRID", "MÁLAGA", "MELILLA", "MURCIA", "NAVARRA", "OURENSE",
            "PALENCIA", "PONTEVEDRA", "SALAMANCA", "SEGOVIA", "SEVILLA",
            "SORIA", "TARRAGONA", "SANTA CRUZ DE TENERIFE", "TERUEL", "TOLEDO",
            "VALENCIA", "VALLADOLID", "BIZKAIA", "ZAMORA", "ZARAGOZA"
        ]

        self._register_handlers()

    def _register_handlers(self):
        """Register all bot handlers"""
        self.dp.message(Command("start"))(self.cmd_start)
        self.dp.message(Command("new_lot"))(self.cmd_new_lot)
        self.dp.message(Command("lots"))(self.cmd_lots)
        self.dp.message(Command("stats"))(self.cmd_stats)
        self.dp.message(Command("report"))(self.cmd_report)

        # Оставляем только существующие обработчики состояний:
        self.dp.message(LotCreationStates.first_name)(self.process_first_name)
        self.dp.message(LotCreationStates.last_name)(self.process_last_name)
        self.dp.message(LotCreationStates.nie)(self.process_nie)
        self.dp.message(LotCreationStates.birth_year)(self.process_birth_year)
        self.dp.message(LotCreationStates.date_range_start)(self.process_date_range_start)
        self.dp.message(LotCreationStates.date_range_end)(self.process_date_range_end)

        # Callback handlers
        self.dp.callback_query(F.data.startswith("procedure:"))(self.callback_procedure)
        self.dp.callback_query(F.data.startswith("province:"))(self.callback_province)
        self.dp.callback_query(F.data.startswith("office:"))(self.callback_office)
        self.dp.callback_query(F.data.startswith("confirm_lot"))(self.callback_confirm_lot)
        self.dp.callback_query(F.data.startswith("cancel_lot"))(self.callback_cancel_lot)
        self.dp.callback_query(F.data.startswith("paid:"))(self.callback_payment_status)

    async def cmd_start(self, message: types.Message):

        if message.chat.id != config.ADMIN_CHAT_ID:
            await message.answer("Доступ запрещен.")
            return

        await message.answer(
            "🤖 CITA Bot запущен!\n\n"
            "Доступные команды:\n"
            "/new_lot - Создать новый лот\n"
            "/lots - Посмотреть активные лоты\n"
            "/stats - Статистика\n"
            "/report - Скачать отчет Excel"
        )

    async def cmd_new_lot(self, message: types.Message, state: FSMContext):
        """Start new lot creation"""
        if message.chat.id != config.ADMIN_CHAT_ID:
            return

        # Check if we can create new lot
        active_lots = await self.db.get_active_lots()
        if len(active_lots) >= config.MAX_ACTIVE_LOTS:
            await message.answer(f"❌ Достигнут лимит активных лотов ({config.MAX_ACTIVE_LOTS})")
            return

        # Show procedure selection
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=f"procedure:{key}")]
            for key, name in self.procedures.items()
        ])

        await message.answer("Выберите процедуру:", reply_markup=keyboard)
        await state.set_state(LotCreationStates.procedure)

    async def process_procedure(self, message: types.Message, state: FSMContext):


        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=f"procedure:{key}")]
            for key, name in self.procedures.items()
        ])

        await message.answer(
            "Выберите процедуру из списка:",
            reply_markup=keyboard
        )

    async def process_province(self, message: types.Message, state: FSMContext):

        keyboard = self._create_province_keyboard()
        await message.answer(
            "Выберите провинцию из списка:",
            reply_markup=keyboard
        )

    async def process_office(self, message: types.Message, state: FSMContext):

        data = await state.get_data()
        province = data.get('province', 'MADRID')

        offices = [
            f"{province} - Oficina Central",
            f"{province} - Oficina Norte",
            f"{province} - Oficina Sur"
        ]

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
                                                            [InlineKeyboardButton(text=office,
                                                                                  callback_data=f"office:{office}")]
                                                            for office in offices
                                                        ] + [[InlineKeyboardButton(text="Все офисы",
                                                                                   callback_data="office:all")]])

        await message.answer(
            "Выберите офис из списка:",
            reply_markup=keyboard
        )


    async def callback_procedure(self, callback: CallbackQuery, state: FSMContext):

        procedure_key = callback.data.split(":")[1]
        procedure_name = self.procedures[procedure_key]

        await state.update_data(procedure=procedure_key, procedure_name=procedure_name)

        # Show province selection
        keyboard = self._create_province_keyboard()
        await callback.message.edit_text(
            f"Выбрана процедура: {procedure_name}\n\nВыберите провинцию:",
            reply_markup=keyboard
        )
        await state.set_state(LotCreationStates.province)
        await callback.answer()

    async def callback_province(self, callback: CallbackQuery, state: FSMContext):

        province = callback.data.split(":")[1]
        await state.update_data(province=province)

        # For demo, show sample offices. In real implementation,
        # you'd fetch actual offices from the site
        offices = [
            f"{province} - Oficina Central",
            f"{province} - Oficina Norte",
            f"{province} - Oficina Sur"
        ]

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
                                                            [InlineKeyboardButton(text=office,
                                                                                  callback_data=f"office:{office}")]
                                                            for office in offices
                                                        ] + [[InlineKeyboardButton(text="Все офисы",
                                                                                   callback_data="office:all")]])

        await callback.message.edit_text(
            f"Выбрана провинция: {province}\n\nВыберите офис:",
            reply_markup=keyboard
        )
        await state.set_state(LotCreationStates.office)
        await callback.answer()

    async def callback_office(self, callback: CallbackQuery, state: FSMContext):

        office = callback.data.split(":", 1)[1]
        await state.update_data(office=office)

        await callback.message.edit_text("Введите имя клиента:")
        await state.set_state(LotCreationStates.first_name)
        await callback.answer()

    async def process_first_name(self, message: types.Message, state: FSMContext):

        await state.update_data(first_name=message.text.strip())
        await message.answer("Введите фамилию клиента:")
        await state.set_state(LotCreationStates.last_name)




    async def process_last_name(self, message: types.Message, state: FSMContext):

        await state.update_data(last_name=message.text.strip())

        # Check if NIE is required for this procedure
        data = await state.get_data()
        procedure = data['procedure']

        if self._nie_required(procedure):
            await message.answer("Введите NIE (или /skip для пропуска):")
            await state.set_state(LotCreationStates.nie)
        else:
            await self._ask_date_range(message, state)

    async def process_nie(self, message: types.Message, state: FSMContext):

        if message.text.strip() != "/skip":
            await state.update_data(nie=message.text.strip())

        # Check if birth year is required
        data = await state.get_data()
        if self._birth_year_required(data['procedure']):
            await message.answer("Введите год рождения (или /skip для пропуска):")
            await state.set_state(LotCreationStates.birth_year)
        else:
            await self._ask_date_range(message, state)

    async def process_birth_year(self, message: types.Message, state: FSMContext):

        if message.text.strip() != "/skip":
            try:
                birth_year = int(message.text.strip())
                await state.update_data(birth_year=birth_year)
            except ValueError:
                await message.answer("Неверный формат года. Введите год рождения или /skip:")
                return

        await self._ask_date_range(message, state)

    async def _ask_date_range(self, message: types.Message, state: FSMContext):

        await message.answer("Введите начальную дату поиска (DD.MM.YYYY):")
        await state.set_state(LotCreationStates.date_range_start)

    async def process_date_range_start(self, message: types.Message, state: FSMContext):

        try:
            start_date = datetime.strptime(message.text.strip(), "%d.%m.%Y").date()
            await state.update_data(date_range_start=start_date)
            await message.answer("Введите конечную дату поиска (DD.MM.YYYY):")
            await state.set_state(LotCreationStates.date_range_end)
        except ValueError:
            await message.answer("Неверный формат даты. Используйте DD.MM.YYYY:")

    async def process_date_range_end(self, message: types.Message, state: FSMContext):
        """Process date range end"""
        try:
            end_date = datetime.strptime(message.text.strip(), "%d.%m.%Y").date()
            data = await state.get_data()

            if end_date <= data['date_range_start']:
                await message.answer("Конечная дата должна быть позже начальной. Введите снова:")
                return

            await state.update_data(date_range_end=end_date)

            # Generate phone and email
            phone = await self.lot_manager.resource_manager.get_available_phone()
            email = await self.lot_manager.resource_manager.generate_email()

            await state.update_data(phone=phone, email=email)

            # Show confirmation
            await self._show_confirmation(message, state)

        except ValueError:
            await message.answer("Неверный формат даты. Используйте DD.MM.YYYY:")

    async def _show_confirmation(self, message: types.Message, state: FSMContext):
        """Show lot confirmation"""
        data = await state.get_data()

        confirmation_text = (
            "📋 Подтверждение данных лота:\n\n"
            f"👤 Клиент: {data['first_name']} {data['last_name']}\n"
            f"📄 Процедура: {data['procedure_name']}\n"
            f"🏛️ Провинция: {data['province']}\n"
            f"🏢 Офис: {data['office']}\n"
        )

        if data.get('nie'):
            confirmation_text += f"🆔 NIE: {data['nie']}\n"
        if data.get('birth_year'):
            confirmation_text += f"📅 Год рождения: {data['birth_year']}\n"

        confirmation_text += (
            f"📆 Период: {data['date_range_start'].strftime('%d.%m.%Y')} - "
            f"{data['date_range_end'].strftime('%d.%m.%Y')}\n"
            f"📱 Телефон: {self._mask_phone(data['phone'])}\n"
            f"📧 Email: {self._mask_email(data['email'])}"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Подтвердить", callback_data="confirm_lot"),
                InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_lot")
            ]
        ])

        await message.answer(confirmation_text, reply_markup=keyboard)
        await state.set_state(LotCreationStates.confirmation)

    async def callback_confirm_lot(self, callback: CallbackQuery, state: FSMContext):
        """Confirm and create lot"""
        data = await state.get_data()

        # Create lot objects
        client_data = ClientData(
            first_name=data['first_name'],
            last_name=data['last_name'],
            nie=data.get('nie'),
            birth_year=data.get('birth_year'),
            tie_expiry=data.get('tie_expiry'),
            document_number=data.get('document_number')
        )

        lot_config = LotConfig(
            procedure=data['procedure'],
            province=data['province'],
            offices=[data['office']] if data['office'] != 'all' else [],
            date_range_start=data['date_range_start'],
            date_range_end=data['date_range_end'],
            phone=data['phone'],
            email=data['email']
        )

        lot = Lot(client_data=client_data, config=lot_config)

        # Save to database
        success = await self.db.create_lot(lot)
        if success:
            await callback.message.edit_text(
                f"✅ Лот создан успешно!\n"
                f"🆔 ID: {lot.id}\n"
                f"📊 Статус: В очереди"
            )
            logger.info(f"Created new lot {lot.id} for {client_data.first_name} {client_data.last_name}")
        else:
            await callback.message.edit_text("❌ Ошибка при создании лота")

        await state.clear()
        await callback.answer()

    async def callback_cancel_lot(self, callback: CallbackQuery, state: FSMContext):
        """Cancel lot creation"""
        await callback.message.edit_text("❌ Создание лота отменено")
        await state.clear()
        await callback.answer()

    async def cmd_lots(self, message: types.Message):
        """Show active lots"""
        if message.chat.id != config.ADMIN_CHAT_ID:
            return

        active_lots = await self.db.get_active_lots()

        if not active_lots:
            await message.answer("📋 Нет активных лотов")
            return

        text = f"📋 Активные лоты ({len(active_lots)}/{config.MAX_ACTIVE_LOTS}):\n\n"

        for lot in active_lots[:10]:  # Show first 10
            status_emoji = "🟡" if lot.status == LotStatus.QUEUED else "🟢"
            text += (
                f"{status_emoji} {lot.client_data.first_name} {lot.client_data.last_name}\n"
                f"   📍 {lot.config.province} | {lot.config.procedure}\n"
                f"   🆔 {lot.id[:8]}...\n\n"
            )

        if len(active_lots) > 10:
            text += f"... и еще {len(active_lots) - 10} лотов"

        await message.answer(text)

    async def cmd_stats(self, message: types.Message):
        """Show statistics"""
        if message.chat.id != config.ADMIN_CHAT_ID:
            return

        try:
            # Get statistics from database
            async with self.db.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT 
                            COUNT(CASE WHEN status = 'active' THEN 1 END) as active,
                            COUNT(CASE WHEN status = 'queued' THEN 1 END) as queued,
                            COUNT(CASE WHEN status = 'caught' AND DATE(created_at) = CURDATE() THEN 1 END) as caught_today,
                            COUNT(CASE WHEN status = 'error' AND DATE(created_at) = CURDATE() THEN 1 END) as errors
                        FROM lots
                    """)
                    stats = await cursor.fetchone()

            text = (
                f"📊 Статистика за сегодня:\n\n"
                f"🟢 Активных лотов: {stats['active'] or 0}\n"
                f"🟡 В очереди: {stats['queued'] or 0}\n"
                f"✅ Поймано CITA: {stats['caught_today'] or 0}\n"
                f"❌ Ошибок: {stats['errors'] or 0}\n"
                f"📈 Лимит лотов: {config.MAX_ACTIVE_LOTS}"
            )

            await message.answer(text)

        except Exception as e:
            logger.error(f"Error getting stats: {e}")
            await message.answer("❌ Ошибка получения статистики")

    async def cmd_report(self, message: types.Message):
        """Generate and send Excel report"""
        if message.chat.id != config.ADMIN_CHAT_ID:
            return

        await message.answer("📊 Генерирую отчет...")

        try:
            file_path = await self.excel_reporter.generate_report()
            document = types.FSInputFile(file_path)
            await message.answer_document(
                document=document,
                caption="📋 Отчет по CITA готов"
            )
        except Exception as e:
            logger.error(f"Error generating report: {e}")
            await message.answer("❌ Ошибка при генерации отчета")

    async def send_cita_notification(self, lot: Lot, cita_date: datetime, cita_code: str):
        """Send CITA caught notification"""
        text = (
            f"🎉 CITA ПОЙМАНА!\n\n"
            f"👤 {lot.client_data.first_name} {lot.client_data.last_name}\n"
            f"📄 {self.procedures.get(lot.config.procedure, lot.config.procedure)}\n"
            f"🏛️ {lot.config.province}\n"
            f"🏢 {lot.config.offices[0] if lot.config.offices else 'Любой офис'}\n"
            f"📅 {cita_date.strftime('%d.%m.%Y в %H:%M')}\n"
            f"🔢 Код CITA: {cita_code}\n"
            f"📱 Телефон: {self._mask_phone(lot.config.phone)}\n"
            f"📧 Email: {self._mask_email(lot.config.email)}\n"
            f"🆔 Лот: {lot.id}"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="💰 Оплачено", callback_data=f"paid:{lot.id}:yes"),
                InlineKeyboardButton(text="⏳ Не оплачено", callback_data=f"paid:{lot.id}:no")
            ]
        ])

        await self.bot.send_message(
            chat_id=config.ADMIN_CHAT_ID,
            text=text,
            reply_markup=keyboard
        )

    async def callback_payment_status(self, callback: CallbackQuery):

        try:
            _, lot_id, status = callback.data.split(":")
            payment_status = PaymentStatus.PAID if status == "yes" else PaymentStatus.NOT_PAID


            async with self.db.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "UPDATE lots SET payment_status = %s WHERE id = %s",
                        (payment_status.value, lot_id)
                    )

            status_text = "💰 Оплачено" if status == "yes" else "⏳ Не оплачено"
            await callback.message.edit_reply_markup(
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=f"✅ {status_text}", callback_data="noop")]
                ])
            )
            await callback.answer(f"Статус оплаты обновлен: {status_text}")

        except Exception as e:
            logger.error(f"Error updating payment status: {e}")
            await callback.answer("❌ Ошибка обновления статуса")

    def _create_province_keyboard(self) -> InlineKeyboardMarkup:

        buttons = []
        for i in range(0, len(self.provinces), 2):
            row = [InlineKeyboardButton(
                text=self.provinces[i],
                callback_data=f"province:{self.provinces[i]}"
            )]
            if i + 1 < len(self.provinces):
                row.append(InlineKeyboardButton(
                    text=self.provinces[i + 1],
                    callback_data=f"province:{self.provinces[i + 1]}"
                ))
            buttons.append(row)
        return InlineKeyboardMarkup(inline_keyboard=buttons)

    def _nie_required(self, procedure: str) -> bool:

        return procedure in ['tie_first_time', 'tie_renewal', 'nie_renewal']

    def _birth_year_required(self, procedure: str) -> bool:

        return procedure in ['tie_first_time', 'tie_renewal']

    def _mask_phone(self, phone: str) -> str:

        return f"{phone[:3]}***{phone[-3:]}" if len(phone) > 6 else phone

    def _mask_email(self, email: str) -> str:

        parts = email.split('@')
        if len(parts) == 2:
            local = parts[0]
            domain = parts[1]
            masked_local = f"{local[:2]}***{local[-2:]}" if len(local) > 4 else local
            return f"{masked_local}@{domain}"
        return email

    async def start(self):

        logger.info("Starting Telegram bot...")
        await self.dp.start_polling(self.bot)

    async def stop(self):

        logger.info("Stopping Telegram bot...")
        await self.bot.session.close()