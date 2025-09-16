import asyncio
import logging
from loguru import logger

from telegram_bot import TelegramBot
from lot_manager import LotManager
from cita_hunter import CitaHunter
from database import DatabaseManager
from resource_manager import ResourceManager
from config import config

# Configure logging
logger.add(
    "logs/cita_bot_{time:YYYY-MM-DD}.log",
    rotation="1 day",
    retention="30 days",
    level="INFO",
    format="{time} | {level} | {message}"
)


class CitaBotApp:
    def __init__(self):
        # Use the MySQL database config
        self.db = DatabaseManager(config.DATABASE_CONFIG)
        self.resource_manager = ResourceManager(self.db)
        self.lot_manager = LotManager(self.db, self.resource_manager)
        self.cita_hunter = CitaHunter(self.db, self.resource_manager)
        self.telegram_bot = TelegramBot(self.db, self.lot_manager)

    async def start(self):
        """Start the application"""
        logger.info("Starting CITA Bot...")

        # Initialize database
        await self.db.init_pool()
        logger.info("Database initialized")

        # Initialize resource manager
        await self.resource_manager.init()
        logger.info("Resource manager initialized")

        # Start components
        tasks = [
            self.telegram_bot.start(),
            self.lot_manager.start(),
            self.cita_hunter.start()
        ]

        logger.info("All components started successfully")
        await asyncio.gather(*tasks)

    async def stop(self):
        """Stop the application"""
        logger.info("Stopping CITA Bot...")

        await self.telegram_bot.stop()
        await self.lot_manager.stop()
        await self.cita_hunter.stop()
        await self.db.close()

        logger.info("CITA Bot stopped")


async def main():
    app = CitaBotApp()
    try:
        await app.start()
    except KeyboardInterrupt:
        logger.info("Received stop signal")
    except Exception as e:
        logger.error(f"Application error: {e}")
    finally:
        await app.stop()


if __name__ == "__main__":
    asyncio.run(main())