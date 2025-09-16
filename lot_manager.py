# lot_manager.py
import asyncio
import random
from datetime import datetime, timedelta
from typing import List, Optional, Dict

import aiomysql
from loguru import logger

from models import Lot, LotStatus, CitaResult
from database import DatabaseManager
from resource_manager import ResourceManager
from config import config


class LotManager:
    def __init__(self, db: DatabaseManager, resource_manager: ResourceManager):
        self.db = db
        self.resource_manager = resource_manager
        self.running = False
        self.processing_queue = asyncio.Queue()

    async def start(self):
        """Start lot manager"""
        self.running = True
        logger.info("Starting lot manager...")

        # Start processing tasks
        await asyncio.gather(
            self._queue_processor(),
            self._status_monitor(),
            self._cleanup_expired()
        )

    async def stop(self):
        """Stop lot manager"""
        self.running = False
        logger.info("Stopping lot manager...")

    async def _queue_processor(self):
        """Process queued lots"""
        while self.running:
            try:
                # Get queued lots
                queued_lots = await self._get_queued_lots()
                active_count = await self._get_active_count()

                # Start new lots if we have capacity
                available_slots = config.MAX_ACTIVE_LOTS - active_count
                lots_to_start = min(len(queued_lots), available_slots)

                for lot in queued_lots[:lots_to_start]:
                    await self._start_lot(lot)

                await asyncio.sleep(10)  # Check every 10 seconds

            except Exception as e:
                logger.error(f"Error in queue processor: {e}")
                await asyncio.sleep(30)

    async def _status_monitor(self):
        """Monitor lot statuses and handle timeouts"""
        while self.running:
            try:
                await self._check_expired_lots()
                await self._cleanup_stuck_lots()
                await asyncio.sleep(60)  # Check every minute

            except Exception as e:
                logger.error(f"Error in status monitor: {e}")
                await asyncio.sleep(60)

    async def _cleanup_expired(self):
        """Cleanup expired lots and banned resources"""
        while self.running:
            try:
                # Clean expired bans
                async with self.db.pool.acquire() as conn:
                    async with conn.cursor() as cursor:
                        await cursor.execute(
                            "DELETE FROM banned_resources WHERE banned_until < NOW()"
                        )

                await asyncio.sleep(3600)  # Clean every hour

            except Exception as e:
                logger.error(f"Error in cleanup: {e}")
                await asyncio.sleep(3600)

    async def _get_queued_lots(self) -> List[Lot]:
        """Get lots in queue"""
        try:
            async with self.db.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT * FROM lots 
                        WHERE status = 'queued' 
                        ORDER BY created_at ASC 
                    """)
                    rows = await cursor.fetchall()
                    return [self.db._row_to_lot(row) for row in rows]
        except Exception as e:
            logger.error(f"Error getting queued lots: {e}")
            return []

    async def _get_active_count(self) -> int:
        """Get count of active lots"""
        try:
            async with self.db.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT COUNT(*) as count FROM lots WHERE status = 'active'"
                    )
                    row = await cursor.fetchone()
                    return row[0] if row else 0
        except Exception as e:
            logger.error(f"Error getting active count: {e}")
            return 0

    async def _start_lot(self, lot: Lot):
        """Start processing a lot"""
        try:
            # Check if resources are available
            phone_banned = await self.db.is_resource_banned('phone', lot.config.phone)
            email_banned = await self.db.is_resource_banned('email', lot.config.email)

            if phone_banned or email_banned:
                # Try to get new resources
                if phone_banned:
                    new_phone = await self.resource_manager.get_available_phone()
                    if new_phone:
                        lot.config.phone = new_phone
                    else:
                        logger.warning(f"No available phones for lot {lot.id}")
                        return

                if email_banned:
                    new_email = await self.resource_manager.generate_email()
                    lot.config.email = new_email

            # Update lot status to active
            await self.db.update_lot_status(lot.id, LotStatus.ACTIVE)
            lot.status = LotStatus.ACTIVE
            lot.started_at = datetime.now()

            # Add to processing queue
            await self.processing_queue.put(lot)

            logger.info(f"Started lot {lot.id} for {lot.client_data.first_name} {lot.client_data.last_name}")

        except Exception as e:
            logger.error(f"Error starting lot {lot.id}: {e}")
            await self.db.update_lot_status(lot.id, LotStatus.ERROR, str(e))

    async def _check_expired_lots(self):
        """Check and mark expired lots"""
        try:
            today = datetime.now().date()
            async with self.db.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    # MySQL JSON syntax for extracting date_range_end
                    await cursor.execute("""
                        SELECT id FROM lots 
                        WHERE status IN ('queued', 'active') 
                        AND DATE(JSON_UNQUOTE(JSON_EXTRACT(config, '$.date_range_end'))) < %s
                    """, (today,))

                    expired_lots = await cursor.fetchall()

                    for row in expired_lots:
                        await self.db.update_lot_status(
                            row[0],  # MySQL returns tuple, not dict
                            LotStatus.EXPIRED,
                            "Date range expired"
                        )
                        logger.info(f"Marked lot {row[0]} as expired")

        except Exception as e:
            logger.error(f"Error checking expired lots: {e}")

    async def _cleanup_stuck_lots(self):
        """Cleanup lots that are stuck in active status too long"""
        try:
            cutoff_time = datetime.now() - timedelta(hours=6)
            async with self.db.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute("""
                        SELECT id FROM lots 
                        WHERE status = 'active' 
                        AND started_at < %s
                    """, (cutoff_time,))

                    stuck_lots = await cursor.fetchall()

                    for row in stuck_lots:
                        await self.db.update_lot_status(
                            row[0],
                            LotStatus.ERROR,
                            "Stuck in active status too long"
                        )
                        logger.warning(f"Marked stuck lot {row[0]} as error")

        except Exception as e:
            logger.error(f"Error cleaning stuck lots: {e}")

    async def get_lot_by_id(self, lot_id: str) -> Optional[Lot]:
        """Get specific lot by ID"""
        return await self.db.get_lot(lot_id)

    async def stop_lot(self, lot_id: str) -> bool:
        """Stop specific lot"""
        try:
            await self.db.update_lot_status(lot_id, LotStatus.STOPPED)
            logger.info(f"Stopped lot {lot_id}")
            return True
        except Exception as e:
            logger.error(f"Error stopping lot {lot_id}: {e}")
            return False

    async def restart_lot(self, lot_id: str) -> bool:
        """Restart stopped/error lot"""
        try:
            lot = await self.db.get_lot(lot_id)
            if not lot:
                return False

            if lot.status in [LotStatus.STOPPED, LotStatus.ERROR]:
                # Reset attempts and status
                async with self.db.pool.acquire() as conn:
                    async with conn.cursor() as cursor:
                        await cursor.execute("""
                            UPDATE lots 
                            SET status = 'queued', attempts = 0, error_message = NULL
                            WHERE id = %s
                        """, (lot_id,))

                logger.info(f"Restarted lot {lot_id}")
                return True
            else:
                logger.warning(f"Cannot restart lot {lot_id} with status {lot.status}")
                return False

        except Exception as e:
            logger.error(f"Error restarting lot {lot_id}: {e}")
            return False