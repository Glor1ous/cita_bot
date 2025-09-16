# excel_reporter.py
import asyncio
import aiomysql
import pandas as pd
from datetime import datetime, timedelta
import os
from typing import List
from loguru import logger

from database import DatabaseManager
from models import Lot, LotStatus


class ExcelReporter:
    def __init__(self, db: DatabaseManager):
        self.db = db

    async def generate_report(self) -> str:

        try:
            # Get all lots from database
            async with self.db.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT 
                            completed_at as date_time,
                            id as lot_id,
                            JSON_UNQUOTE(JSON_EXTRACT(client_data, '$.first_name')) as first_name,
                            JSON_UNQUOTE(JSON_EXTRACT(client_data, '$.last_name')) as last_name,
                            JSON_UNQUOTE(JSON_EXTRACT(config, '$.procedure')) as `procedure`,
                            JSON_UNQUOTE(JSON_EXTRACT(config, '$.province')) as province,
                            JSON_UNQUOTE(JSON_EXTRACT(config, '$.offices')) as office,
                            cita_date,
                            CASE 
                                WHEN cita_date IS NOT NULL THEN 
                                    CONCAT(HOUR(cita_date), ':', LPAD(MINUTE(cita_date), 2, '0'))
                                ELSE NULL 
                            END as cita_time,
                            cita_code,
                            JSON_UNQUOTE(JSON_EXTRACT(config, '$.phone')) as phone,
                            JSON_UNQUOTE(JSON_EXTRACT(config, '$.email')) as email,
                            payment_status,
                            proxy_id,
                            error_message
                        FROM lots 
                        WHERE status IN ('caught', 'error', 'expired')
                        ORDER BY completed_at DESC
                    """)

                    rows = await cursor.fetchall()

            # Convert to DataFrame
            data = []
            for row in rows:
                data.append({
                    'Дата/время фиксации': row['date_time'].strftime('%d.%m.%Y %H:%M') if row['date_time'] else '',
                    'Лот ID': row['lot_id'],
                    'Имя': row['first_name'] or '',
                    'Фамилия': row['last_name'] or '',
                    'Процедура': row['procedure'] or '',
                    'Провинция': row['province'] or '',
                    'Офис': row['office'] or '',
                    'Дата CITA': row['cita_date'].strftime('%d.%m.%Y') if row['cita_date'] else '',
                    'Время CITA': row['cita_time'] or '',
                    'Номер CITA': row['cita_code'] or '',
                    'Телефон (маска)': self._mask_phone(row['phone']) if row['phone'] else '',
                    'Email (маска)': self._mask_email(row['email']) if row['email'] else '',
                    'Статус оплаты': 'Оплачено' if row['payment_status'] == 'paid' else 'Не оплачено',
                    'Прокси ID': row['proxy_id'] or '',
                    'Примечание/ошибка': row['error_message'] or ''
                })

            df = pd.DataFrame(data)

            # Generate filename
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"cita_report_{timestamp}.xlsx"

            # Use temp directory that works on both Windows and Linux
            import tempfile
            temp_dir = tempfile.gettempdir()
            filepath = os.path.join(temp_dir, filename)

            # Save to Excel
            with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
                df.to_excel(writer, sheet_name='CITA Report', index=False)

                # Auto-adjust column widths
                worksheet = writer.sheets['CITA Report']
                for column in worksheet.columns:
                    max_length = 0
                    column = [cell for cell in column]
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 50)
                    worksheet.column_dimensions[column[0].column_letter].width = adjusted_width

            logger.info(f"Generated Excel report: {filepath}")
            return filepath

        except Exception as e:
            logger.error(f"Error generating Excel report: {e}")
            raise

    def _mask_phone(self, phone: str) -> str:
        """Mask phone number"""
        if not phone:
            return ""
        return f"{phone[:3]}***{phone[-3:]}" if len(phone) > 6 else phone

    def _mask_email(self, email: str) -> str:
        """Mask email address"""
        if not email:
            return ""
        try:
            parts = email.split('@')
            if len(parts) == 2:
                local = parts[0]
                domain = parts[1]
                masked_local = f"{local[:2]}***{local[-2:]}" if len(local) > 4 else local
                return f"{masked_local}@{domain}"
            return email
        except Exception as e:
            logger.error(f"Error masking email: {e}")
            return email