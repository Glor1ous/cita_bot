# sms_receiver.py
import asyncio
from typing import Optional
from loguru import logger
import httpx
from config import config

class SMSReceiver:
    def __init__(self):
        self.api_key = config.SMS_API_KEY
        self.base_url = config.SMS_PROVIDER_API

    async def get_code(self, phone: str, timeout: int = 120) -> Optional[str]:

        try:


            start_time = asyncio.get_event_loop().time()

            while (asyncio.get_event_loop().time() - start_time) < timeout:
                try:
                    async with httpx.AsyncClient() as client:

                        response = await client.get(
                            f"{self.base_url}/getSMS",
                            params={
                                'api_key': self.api_key,
                                'phone': phone,
                                'service': 'spanish_gov'
                            }
                        )

                        if response.status_code == 200:
                            data = response.json()
                            if data.get('status') == 'ok' and data.get('code'):
                                return data['code']

                except Exception as e:
                    logger.error(f"Error getting SMS for {phone}: {e}")

                await asyncio.sleep(5)

            logger.warning(f"SMS timeout for phone {phone}")
            return None

        except Exception as e:
            logger.error(f"Error in SMS receiver: {e}")
            return None