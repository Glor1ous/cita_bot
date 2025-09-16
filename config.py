# config.py
import os
from dataclasses import dataclass, field
from typing import List, Optional, Dict
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    # Telegram Bot Configuration
    TELEGRAM_TOKEN: str = os.getenv('TELEGRAM_TOKEN')
    ADMIN_CHAT_ID: int = int(os.getenv('ADMIN_CHAT_ID', 0))

    # MySQL Database Configuration
    DATABASE_CONFIG: Dict = field(default_factory=lambda: {
        'host': os.getenv('DB_HOST', 'localhost'),
        'port': int(os.getenv('DB_PORT', 3306)),
        'user': os.getenv('DB_USER', 'root'),
        'password': os.getenv('DB_PASSWORD', ''),
        'database': os.getenv('DB_NAME', 'cita_bot'),
    })

    # Redis (optional, for caching)
    REDIS_URL: str = os.getenv('REDIS_URL', 'redis://localhost:6379')

    # Proxy settings
    PROXY_PROVIDER_API: str = os.getenv('PROXY_PROVIDER_API')
    PROXY_USER: str = os.getenv('PROXY_USER')
    PROXY_PASS: str = os.getenv('PROXY_PASS')

    # SMS provider
    SMS_PROVIDER_API: str = os.getenv('SMS_PROVIDER_API')
    SMS_API_KEY: str = os.getenv('SMS_API_KEY')

    # CAPTCHA solver
    CAPTCHA_API_KEY: str = os.getenv('CAPTCHA_API_KEY')

    # Bot settings
    MAX_ACTIVE_LOTS: int = int(os.getenv('MAX_ACTIVE_LOTS', 40))
    DEFAULT_CHECK_INTERVAL: int = int(os.getenv('DEFAULT_CHECK_INTERVAL', 300))  # 5 minutes
    MAX_RETRIES: int = int(os.getenv('MAX_RETRIES', 3))

    # Rate limits
    PHONE_DAILY_LIMIT: int = int(os.getenv('PHONE_DAILY_LIMIT', 4))
    PHONE_BAN_HOURS: int = int(os.getenv('PHONE_BAN_HOURS', 24))
    PHONE_MONTHLY_BAN_DAYS: int = int(os.getenv('PHONE_MONTHLY_BAN_DAYS', 30))

    # Site settings - ИСПРАВЛЕНО согласно ТЗ
    CITA_BASE_URL: str = os.getenv('CITA_BASE_URL', "https://seda.administracionespublicas.gob.es/")

    # Selenium settings
    CHROME_DRIVER_PATH: str = os.getenv('CHROME_DRIVER_PATH', '/usr/local/bin/chromedriver')
    HEADLESS_MODE: bool = os.getenv('HEADLESS_MODE', 'true').lower() == 'true'
    USER_AGENT_ROTATION: bool = os.getenv('USER_AGENT_ROTATION', 'true').lower() == 'true'
    RANDOM_DELAYS: bool = os.getenv('RANDOM_DELAYS', 'true').lower() == 'true'

    # Validation
    def __post_init__(self):
        if not self.TELEGRAM_TOKEN:
            raise ValueError("TELEGRAM_TOKEN is required")
        if not self.ADMIN_CHAT_ID:
            raise ValueError("ADMIN_CHAT_ID is required")
        if not self.DATABASE_CONFIG['password']:
            print("Warning: Database password is empty")


config = Config()