# resource_manager.py
import asyncio
import random
import string
from datetime import datetime, timedelta
from typing import List, Optional, Dict
from loguru import logger
import httpx
import requests

from config import config


class ResourceManager:
    def __init__(self, db):
        self.db = db
        self.proxies: List[Dict] = []
        self.current_proxy_index = 0
        self.phone_pool: List[str] = []
        self.used_emails: set = set()

    async def init(self):

        await self._load_smartproxy_config()
        await self._load_phone_pool()
        logger.info("Resource manager initialized")

    async def _load_smartproxy_config(self):

        try:

            base_endpoints = [
                {'host': 'gate.smartproxy.com', 'port': 8000},
                {'host': 'gate.smartproxy.com', 'port': 8001},
                {'host': 'gate.smartproxy.com', 'port': 3120},
            ]

            for i, endpoint in enumerate(base_endpoints):
                for session_id in range(1, 6):
                    proxy_config = {
                        'id': f'smartproxy_{i}_{session_id}',
                        'host': endpoint['host'],
                        'port': endpoint['port'],

                        'user': f"{config.PROXY_USER}-session-{session_id}",
                        'pass': config.PROXY_PASS,
                        'country': 'ES',
                        'session_id': session_id,
                        'last_used': None,
                        'banned_until': None,
                        'success_count': 0,
                        'total_attempts': 0
                    }
                    self.proxies.append(proxy_config)

            logger.info(f"Loaded {len(self.proxies)} SmartProxy configurations")


            await self._test_proxies()

        except Exception as e:
            logger.error(f"Error loading SmartProxy config: {e}")

    async def _test_proxies(self):

        working_proxies = 0

        for proxy in self.proxies[:5]:  # Test first 5
            try:
                if await self.test_proxy(proxy):
                    working_proxies += 1
                else:

                    proxy['banned_until'] = datetime.now() + timedelta(minutes=30)
            except Exception as e:
                logger.debug(f"Error testing proxy {proxy['id']}: {e}")

        if working_proxies > 0:
            logger.info(f"Successfully tested {working_proxies} proxies")
        else:
            logger.warning("No working proxies found! Check your SmartProxy credentials")

    async def _load_phone_pool(self):
        """Load available Spanish phone numbers"""
        try:

            self.phone_pool = [
                '+34600123456', '+34600123457', '+34600123458', '+34600123459',
                '+34600123460', '+34600123461', '+34600123462', '+34600123463',
                '+34600123464', '+34600123465', '+34611234567', '+34622345678',
                '+34633456789', '+34644567890', '+34655678901', '+34666789012',
                '+34677890123', '+34688901234', '+34699012345', '+34700123456'
            ]
            logger.info(f"Loaded {len(self.phone_pool)} phone numbers")

        except Exception as e:
            logger.error(f"Error loading phone pool: {e}")

    async def get_available_proxy(self) -> Optional[Dict]:

        if not self.proxies:
            return None


        now = datetime.now()
        available_proxies = [
            p for p in self.proxies
            if not p.get('banned_until') or p['banned_until'] < now
        ]

        if not available_proxies:
            logger.warning("No available proxies")
            return None


        available_proxies.sort(key=lambda x: (
            -x.get('success_count', 0) / max(x.get('total_attempts', 1), 1),
            x.get('total_attempts', 0)
        ))

        proxy = available_proxies[0]
        proxy['last_used'] = now
        proxy['total_attempts'] = proxy.get('total_attempts', 0) + 1

        logger.debug(f"Selected proxy {proxy['id']} (attempts: {proxy['total_attempts']})")
        return proxy

    async def test_proxy(self, proxy: Dict) -> bool:
        """Test if proxy is working - FIXED"""
        try:

            proxy_url = f"http://{proxy['user']}:{proxy['pass']}@{proxy['host']}:{proxy['port']}"

            async with httpx.AsyncClient(
                    proxies={
                        "http://": proxy_url,
                        "https://": proxy_url
                    },
                    timeout=30.0,
                    verify=False
            ) as client:
                # Test with a simple endpoint first
                response = await client.get("http://httpbin.org/ip")

                if response.status_code == 200:
                    data = response.json()
                    origin_ip = data.get('origin', 'unknown')
                    logger.debug(f"Proxy {proxy['id']} working. IP: {origin_ip}")
                    proxy['success_count'] = proxy.get('success_count', 0) + 1
                    return True
                else:
                    logger.debug(f"Proxy {proxy['id']} returned status {response.status_code}")
                    return False

        except Exception as e:
            logger.debug(f"Proxy test failed for {proxy['id']}: {e}")
            return False

    async def ban_proxy(self, proxy_id: str, duration_hours: int = 1):

        for proxy in self.proxies:
            if proxy['id'] == proxy_id:
                proxy['banned_until'] = datetime.now() + timedelta(hours=duration_hours)
                logger.info(f"Banned proxy {proxy_id} for {duration_hours} hours")
                break

    async def get_available_phone(self) -> Optional[str]:

        if not self.phone_pool:
            await self._load_phone_pool()

        # Check which phones are not banned
        available_phones = []
        for phone in self.phone_pool:
            banned = await self._is_phone_banned(phone)
            if not banned:
                available_phones.append(phone)

        if not available_phones:
            logger.warning("No available phone numbers")
            return None

        return random.choice(available_phones)

    async def _is_phone_banned(self, phone: str) -> bool:
        """Check if phone is banned"""
        try:
            if not self.db.pool:
                return False

            async with self.db.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute("""
                        SELECT banned_until FROM banned_resources 
                        WHERE resource_type = %s AND resource_value = %s 
                        AND banned_until > NOW()
                    """, ('phone', phone))
                    row = await cursor.fetchone()
                    return row is not None
        except Exception as e:
            logger.error(f"Error checking phone ban status: {e}")
            return False

    async def generate_email(self) -> str:

        while True:
            # Generate random email
            random_part = ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))
            domain = random.choice(['gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com'])
            email = f"cita_{random_part}@{domain}"

            if email not in self.used_emails:
                self.used_emails.add(email)
                return email

    async def ban_phone(self, phone: str, error_type: int):
        """Ban phone based on error type"""
        if error_type == 5:  # Daily limit
            ban_until = datetime.now() + timedelta(hours=config.PHONE_BAN_HOURS)
            reason = "Daily limit reached"
        elif error_type == 6:  # Monthly ban
            ban_until = datetime.now() + timedelta(days=config.PHONE_MONTHLY_BAN_DAYS)
            reason = "Monthly ban"
        else:
            ban_until = datetime.now() + timedelta(hours=1)
            reason = f"Error {error_type}"

        await self.db.ban_resource('phone', phone, ban_until, reason)
        logger.info(f"Banned phone {phone} until {ban_until} ({reason})")

    async def get_resource_stats(self) -> Dict:
        """Get resource statistics"""
        try:
            available_proxies = len([
                p for p in self.proxies
                if not p.get('banned_until') or p['banned_until'] < datetime.now()
            ])

            available_phones = 0
            for phone in self.phone_pool:
                if not await self._is_phone_banned(phone):
                    available_phones += 1

            return {
                'total_proxies': len(self.proxies),
                'available_proxies': available_proxies,
                'total_phones': len(self.phone_pool),
                'available_phones': available_phones,
                'used_emails': len(self.used_emails)
            }

        except Exception as e:
            logger.error(f"Error getting resource stats: {e}")
            return {}

    def get_proxy_auth_string(self, proxy: Dict) -> str:

        return f"{proxy['user']}:{proxy['pass']}@{proxy['host']}:{proxy['port']}"