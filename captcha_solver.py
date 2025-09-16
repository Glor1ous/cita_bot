import asyncio
import pytesseract
from PIL import Image
import httpx
import base64
from typing import Optional
from loguru import logger
from config import config


class CaptchaSolver:
    def __init__(self):
        self.api_key = config.CAPTCHA_API_KEY

    async def solve(self, captcha_src: str) -> Optional[str]:

        try:
            if captcha_src.startswith('data:image'):

                image_data = captcha_src.split(',')[1]
                image_bytes = base64.b64decode(image_data)


                with open('/tmp/captcha.png', 'wb') as f:
                    f.write(image_bytes)

                image = Image.open('/tmp/captcha.png')
                text = pytesseract.image_to_string(
                    image,
                    config='--psm 8 -c tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
                )
                return text.strip()

            else:
                # URL image - download first
                async with httpx.AsyncClient() as client:
                    response = await client.get(captcha_src)
                    if response.status_code == 200:
                        with open('/tmp/captcha.png', 'wb') as f:
                            f.write(response.content)

                        image = Image.open('/tmp/captcha.png')
                        text = pytesseract.image_to_string(image, config='--psm 8')
                        return text.strip()

        except Exception as e:
            logger.error(f"Error solving captcha: {e}")
            return None

    async def solve_with_service(self, captcha_src: str) -> Optional[str]:

        if not self.api_key:
            return await self.solve(captcha_src)  # Fallback to OCR

        try:

            async with httpx.AsyncClient() as client:
                # Submit captcha
                response = await client.post(
                    "https://2captcha.com/in.php",
                    data={
                        'key': self.api_key,
                        'method': 'base64',
                        'body': captcha_src
                    }
                )

                if response.status_code != 200:
                    return None

                captcha_id = response.text.split('|')[1] if '|' in response.text else None
                if not captcha_id:
                    return None

                # Wait for solution
                for _ in range(30):  # 5 minutes max
                    await asyncio.sleep(10)

                    result_response = await client.get(
                        "https://2captcha.com/res.php",
                        params={
                            'key': self.api_key,
                            'action': 'get',
                            'id': captcha_id
                        }
                    )

                    if "CAPCHA_NOT_READY" in result_response.text:
                        continue
                    elif result_response.text.startswith("OK|"):
                        return result_response.text.split('|')[1]
                    else:
                        break

            return None

        except Exception as e:
            logger.error(f"Error solving captcha with service: {e}")
            return await self.solve(captcha_src)