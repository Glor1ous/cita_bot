# cita_hunter.py
import asyncio
import random
from datetime import datetime
from typing import Optional, Dict, List

import aiomysql
from loguru import logger
import httpx
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from fake_useragent import UserAgent

from models import Lot, LotStatus, CitaResult
from database import DatabaseManager
from resource_manager import ResourceManager
from captcha_solver import CaptchaSolver
from sms_receiver import SMSReceiver
from config import config


class CitaHunter:
    def __init__(self, db: DatabaseManager, resource_manager: ResourceManager):
        self.db = db
        self.resource_manager = resource_manager
        self.captcha_solver = CaptchaSolver()
        self.sms_receiver = SMSReceiver()
        self.running = False
        self.active_sessions: Dict[str, webdriver.Chrome] = {}
        self.notification_queue = asyncio.Queue()

    async def start(self):
        """Start CITA hunting"""
        self.running = True
        logger.info("Starting CITA hunter...")

        # Start hunting loop
        await asyncio.gather(
            self._hunting_loop(),
            self._notification_processor()
        )

    async def stop(self):
        """Stop CITA hunting"""
        self.running = False

        # Close all browser sessions
        for driver in self.active_sessions.values():
            try:
                driver.quit()
            except:
                pass
        self.active_sessions.clear()

        logger.info("CITA hunter stopped")

    async def _hunting_loop(self):
        """Main hunting loop"""
        while self.running:
            try:
                # Get active lots
                active_lots = await self._get_active_lots()

                if not active_lots:
                    await asyncio.sleep(30)
                    continue

                # Shuffle lots to avoid patterns
                random.shuffle(active_lots)

                # Process each lot
                for lot in active_lots:
                    if not self.running:
                        break

                    try:
                        result = await self._hunt_cita(lot)
                        if result:
                            await self._handle_cita_found(lot, result)
                        else:
                            # Add random delay between attempts
                            await asyncio.sleep(random.uniform(10, 30))

                    except Exception as e:
                        logger.error(f"Error hunting CITA for lot {lot.id}: {e}")
                        await self._handle_hunt_error(lot, str(e))

                # Main loop delay
                await asyncio.sleep(config.DEFAULT_CHECK_INTERVAL)

            except Exception as e:
                logger.error(f"Error in hunting loop: {e}")
                await asyncio.sleep(60)

    async def _get_active_lots(self) -> List[Lot]:
        """Get active lots for hunting"""
        try:
            async with self.db.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT * FROM lots 
                        WHERE status = 'active'
                        ORDER BY started_at ASC
                    """)
                    rows = await cursor.fetchall()
                    return [self.db._row_to_lot(row) for row in rows]
        except Exception as e:
            logger.error(f"Error getting active lots: {e}")
            return []

    async def _hunt_cita(self, lot: Lot) -> Optional[CitaResult]:
        """Hunt for CITA for specific lot"""
        driver = None
        proxy = None

        try:
            # Get proxy
            proxy = await self.resource_manager.get_available_proxy()
            if not proxy:
                logger.warning(f"No available proxy for lot {lot.id}")
                return None

            # Create browser session
            driver = await self._create_driver_session(proxy)
            if not driver:
                return None

            # Store proxy info in lot for tracking
            lot.proxy_id = proxy['id']

            # Navigate to CITA site
            driver.get(config.CITA_BASE_URL)
            await asyncio.sleep(random.uniform(2, 5))

            # Fill the form
            success = await self._fill_cita_form(driver, lot)
            if not success:
                return None

            # Check for available dates
            available_dates = await self._check_available_dates(driver, lot)
            if available_dates:
                # Book the first available date
                return await self._book_cita(driver, lot, available_dates[0])

            return None

        except Exception as e:
            logger.error(f"Error in CITA hunt for lot {lot.id}: {e}")

            # Handle specific errors
            if "error 5" in str(e).lower():
                await self.resource_manager.ban_phone(lot.config.phone, 5)
            elif "error 6" in str(e).lower():
                await self.resource_manager.ban_phone(lot.config.phone, 6)
            elif "blocked" in str(e).lower() and proxy:
                await self.resource_manager.ban_proxy(proxy['id'], 2)

            return None

        finally:
            if driver:
                try:
                    driver.quit()
                except:
                    pass

    async def _create_driver_session(self, proxy: Dict) -> Optional[webdriver.Chrome]:
        """Create Chrome driver with SmartProxy configuration"""
        try:
            options = Options()
            options.add_argument('--headless')
            options.add_argument('--no-sandbox')
            options.add_argument('--disable-dev-shm-usage')
            options.add_argument('--disable-blink-features=AutomationControlled')
            options.add_argument('--disable-extensions')
            options.add_argument('--disable-plugins-discovery')
            options.add_argument('--disable-web-security')
            options.add_argument('--disable-features=VizDisplayCompositor')
            options.add_experimental_option("excludeSwitches", ["enable-automation"])
            options.add_experimental_option('useAutomationExtension', False)

            # Важно: добавляем аргументы для обхода детекции
            options.add_argument('--disable-blink-features=AutomationControlled')
            options.add_argument(
                '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')

            # SmartProxy configuration - ИСПРАВЛЕНО
            proxy_str = f"{proxy['user']}:{proxy['pass']}@{proxy['host']}:{proxy['port']}"
            options.add_argument(f'--proxy-server=http://{proxy_str}')

            # Дополнительные настройки для SmartProxy
            options.add_argument('--proxy-auth-method=basic')
            options.add_argument('--ignore-certificate-errors')
            options.add_argument('--ignore-ssl-errors')
            options.add_argument('--ignore-certificate-errors-spki-list')

            # Random user agent для дополнительной анонимности
            from fake_useragent import UserAgent
            ua = UserAgent()
            spanish_ua = self._get_spanish_user_agent()  # Получаем испанский user agent
            options.add_argument(f'--user-agent={spanish_ua}')

            # Window size randomization
            width = random.randint(1200, 1920)
            height = random.randint(800, 1080)
            options.add_argument(f'--window-size={width},{height}')

            # Важно: указываем язык браузера как испанский
            options.add_argument('--lang=es-ES')
            options.add_argument('--accept-language=es-ES,es;q=0.9,en;q=0.8')

            driver = webdriver.Chrome(options=options)

            # Важные настройки для обхода детекции
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            driver.execute_script("Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]})")
            driver.execute_script(
                "Object.defineProperty(navigator, 'languages', {get: () => ['es-ES', 'es', 'en-US', 'en']})")

            # Устанавливаем геолокацию на Испанию (приблизительно)
            driver.execute_cdp_cmd("Emulation.setGeolocationOverride", {
                "latitude": 40.4168,  # Madrid
                "longitude": -3.7038,
                "accuracy": 100
            })

            # Устанавливаем timezone на Madrid
            driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {
                "timezoneId": "Europe/Madrid"
            })

            # Set timeouts
            driver.implicitly_wait(10)
            driver.set_page_load_timeout(45)  # Увеличили timeout для прокси

            logger.debug(f"Created Chrome driver with SmartProxy {proxy['id']}")
            return driver

        except Exception as e:
            logger.error(f"Error creating driver session: {e}")
            return None

    def _get_spanish_user_agent(self) -> str:
        """Get Spanish-localized user agent"""
        spanish_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ]
        return random.choice(spanish_agents)

    async def _validate_proxy_connection(self, driver: webdriver.Chrome, proxy: Dict) -> bool:

        try:
            # Проверяем IP адрес
            driver.get("https://httpbin.org/ip")
            await asyncio.sleep(2)

            page_text = driver.find_element(By.TAG_NAME, "body").text
            if "origin" in page_text:
                logger.debug(f"Proxy {proxy['id']} IP check successful")
                return True
            else:
                logger.warning(f"Proxy {proxy['id']} IP check failed")
                return False

        except Exception as e:
            logger.warning(f"Proxy validation failed for {proxy['id']}: {e}")
            return False

    async def _fill_cita_form(self, driver: webdriver.Chrome, lot: Lot) -> bool:
        """Fill CITA form on the website with improved error handling"""
        try:
            wait = WebDriverWait(driver, 10)

            procedure_selected = False


            try:
                procedure_select = wait.until(
                    EC.presence_of_element_located((By.NAME, "tramiteGrupo[0]"))
                )


                procedure_mapping = {
                    'tie_renewal': ['renovación', 'renovacion', 'TIE', 'renovar'],
                    'policia_extranjeria': ['policía', 'policia', 'extranjería', 'extranjeria'],
                    'tie_first_time': ['primera vez', 'expedición', 'expedicion', 'TIE'],
                    'nie_first_time': ['NIE', 'primera vez', 'asignación', 'asignacion'],
                    'nie_renewal': ['NIE', 'renovación', 'renovacion']
                }

                keywords = procedure_mapping.get(lot.config.procedure, [lot.config.procedure])

                for keyword in keywords:
                    try:
                        option = driver.find_element(
                            By.XPATH,
                            f"//option[contains(translate(text(), 'ÁÉÍÓÚÑ', 'AEIOUN'), '{keyword.upper()}')]"
                        )
                        option.click()
                        procedure_selected = True
                        logger.info(f"Selected procedure via dropdown with keyword: {keyword}")
                        break
                    except NoSuchElementException:
                        continue

            except TimeoutException:
                pass


            if not procedure_selected:
                try:

                    procedure_links = driver.find_elements(By.XPATH,
                                                           "//a[contains(@href, 'tramite') or contains(@onclick, 'tramite')]")

                    for link in procedure_links:
                        link_text = link.get_attribute('textContent') or link.text or ''
                        link_href = link.get_attribute('href') or ''


                        if self._matches_procedure(lot.config.procedure, link_text + ' ' + link_href):
                            link.click()
                            procedure_selected = True
                            logger.info(f"Selected procedure via link: {link_text[:50]}")
                            break

                except Exception as e:
                    logger.warning(f"Error searching procedure links: {e}")


            if not procedure_selected:
                try:

                    js_elements = driver.find_elements(By.XPATH, "//div[@onclick or @data-procedure or @data-tramite]")

                    for element in js_elements:
                        element_text = element.get_attribute('textContent') or element.text or ''
                        data_attrs = element.get_attribute('data-procedure') or element.get_attribute(
                            'data-tramite') or ''

                        if self._matches_procedure(lot.config.procedure, element_text + ' ' + data_attrs):
                            driver.execute_script("arguments[0].click();", element)
                            procedure_selected = True
                            logger.info(f"Selected procedure via JS click: {element_text[:50]}")
                            break

                except Exception as e:
                    logger.warning(f"Error with JS procedure selection: {e}")

            if not procedure_selected:

                await self._log_available_options(driver, lot)
                logger.error(f"Could not find procedure {lot.config.procedure}")
                return False

            await asyncio.sleep(random.uniform(1, 3))


            province_selected = await self._select_province_improved(driver, lot)
            if not province_selected:
                return False


            continue_clicked = await self._click_continue_button(driver)
            if not continue_clicked:
                return False

            await asyncio.sleep(random.uniform(2, 4))


            await self._fill_personal_data(driver, lot)


            captcha_solved = await self._solve_captcha(driver)
            if not captcha_solved:
                logger.warning(f"Failed to solve captcha for lot {lot.id}")
                return False


            submit_clicked = await self._click_submit_button(driver)
            if not submit_clicked:
                return False

            await asyncio.sleep(random.uniform(3, 6))


            sms_handled = await self._handle_sms_verification(driver, lot)
            if not sms_handled:
                return False

            return True

        except Exception as e:
            logger.error(f"Error filling form for lot {lot.id}: {e}")


            try:
                page_title = driver.title
                current_url = driver.current_url
                logger.error(f"Error context - Title: {page_title}, URL: {current_url}")


                await self._detect_site_changes(driver)

            except Exception as debug_error:
                logger.error(f"Error getting debug info: {debug_error}")

            return False

    async def _log_available_options(self, driver: webdriver.Chrome, lot: Lot):

        try:
            logger.debug(f"=== DETAILED PAGE ANALYSIS for lot {lot.id} ===")


            logger.debug(f"Page title: {driver.title}")
            logger.debug(f"Current URL: {driver.current_url}")
            logger.debug(f"Page ready state: {driver.execute_script('return document.readyState')}")


            page_source = driver.page_source
            logger.debug(f"Page source length: {len(page_source)} characters")


            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"page_source_{lot.id}_{timestamp}.html"
            try:
                with open(filename, 'w', encoding='utf-8') as f:
                    f.write(page_source)
                logger.debug(f"Full page source saved to: {filename}")
            except Exception as e:
                logger.debug(f"Could not save page source: {e}")

            # Check for common error indicators
            error_indicators = [
                "error", "erro", "блокирован", "blocked", "access denied",
                "maintenance", "mantenimiento", "503", "502", "404", "403",
                "cloudflare", "captcha", "bot", "automatizado", "suspicious"
            ]

            page_lower = page_source.lower()
            found_errors = []
            for indicator in error_indicators:
                if indicator in page_lower:
                    found_errors.append(indicator)

            if found_errors:
                logger.debug(f"Potential error indicators found: {found_errors}")


            try:
                visible_text = driver.find_element(By.TAG_NAME, "body").text
                logger.debug(f"Visible text length: {len(visible_text)} characters")
                logger.debug(f"First 500 characters of visible text: {visible_text[:500]}...")


                spanish_keywords = [
                    "tramite", "trámite", "procedimiento", "cita", "renovacion", "renovación",
                    "TIE", "NIE", "extranjeria", "extranjería", "policia", "policía",
                    "primera vez", "expedicion", "expedición", "asignacion", "asignación"
                ]

                found_keywords = []
                for keyword in spanish_keywords:
                    if keyword.lower() in visible_text.lower():
                        found_keywords.append(keyword)

                if found_keywords:
                    logger.debug(f"Found Spanish procedure keywords: {found_keywords}")
                else:
                    logger.debug("No Spanish procedure keywords found in visible text")

            except Exception as e:
                logger.debug(f"Could not extract visible text: {e}")


            all_forms = driver.find_elements(By.TAG_NAME, "form")
            logger.debug(f"Found {len(all_forms)} form elements")

            for i, form in enumerate(all_forms):
                try:
                    form_action = form.get_attribute('action') or 'no action'
                    form_method = form.get_attribute('method') or 'no method'
                    form_id = form.get_attribute('id') or 'no id'
                    form_class = form.get_attribute('class') or 'no class'
                    logger.debug(
                        f"Form {i}: action='{form_action}', method='{form_method}', id='{form_id}', class='{form_class}'")

                    # Get all inputs in this form
                    inputs = form.find_elements(By.TAG_NAME, "input")
                    for j, inp in enumerate(inputs[:10]):  # Limit to first 10
                        inp_name = inp.get_attribute('name') or 'no name'
                        inp_type = inp.get_attribute('type') or 'no type'
                        inp_id = inp.get_attribute('id') or 'no id'
                        inp_value = inp.get_attribute('value') or 'no value'
                        logger.debug(
                            f"  Input {j}: name='{inp_name}', type='{inp_type}', id='{inp_id}', value='{inp_value}'")

                except Exception as e:
                    logger.debug(f"Error analyzing form {i}: {e}")


            all_selects = driver.find_elements(By.TAG_NAME, "select")
            logger.debug(f"Found {len(all_selects)} select elements")

            for i, select in enumerate(all_selects):
                try:
                    select_name = select.get_attribute('name') or 'no name'
                    select_id = select.get_attribute('id') or 'no id'
                    logger.debug(f"Select {i}: name='{select_name}', id='{select_id}'")

                    options = select.find_elements(By.TAG_NAME, "option")
                    logger.debug(f"  Has {len(options)} options:")
                    for j, option in enumerate(options[:10]):  # First 10 options
                        opt_text = option.text or 'no text'
                        opt_value = option.get_attribute('value') or 'no value'
                        logger.debug(f"    Option {j}: text='{opt_text}', value='{opt_value}'")

                except Exception as e:
                    logger.debug(f"Error analyzing select {i}: {e}")


            clickable_elements = driver.find_elements(By.XPATH,
                                                      "//a | //button | //input[@type='button'] | //input[@type='submit']")
            logger.debug(f"Found {len(clickable_elements)} clickable elements")

            for i, elem in enumerate(clickable_elements[:20]):
                try:
                    tag_name = elem.tag_name
                    elem_text = elem.text or 'no text'
                    elem_href = elem.get_attribute('href') or 'no href'
                    elem_onclick = elem.get_attribute('onclick') or 'no onclick'
                    elem_id = elem.get_attribute('id') or 'no id'
                    elem_class = elem.get_attribute('class') or 'no class'

                    logger.debug(
                        f"Clickable {i} ({tag_name}): text='{elem_text[:50]}', href='{elem_href}', onclick='{elem_onclick[:50]}', id='{elem_id}', class='{elem_class}'")

                except Exception as e:
                    logger.debug(f"Error analyzing clickable element {i}: {e}")


            data_elements = driver.find_elements(By.XPATH, "//*[@data-*]")
            logger.debug(f"Found {len(data_elements)} elements with data attributes")

            for i, elem in enumerate(data_elements[:10]):
                try:
                    tag_name = elem.tag_name
                    all_attrs = driver.execute_script("""
                        var items = {};
                        for (let i = 0; i < arguments[0].attributes.length; i++) {
                            let attr = arguments[0].attributes[i];
                            if (attr.name.startsWith('data-')) {
                                items[attr.name] = attr.value;
                            }
                        }
                        return items;
                    """, elem)

                    if all_attrs:
                        logger.debug(f"Data element {i} ({tag_name}): {all_attrs}")

                except Exception as e:
                    logger.debug(f"Error analyzing data element {i}: {e}")


            try:

                await asyncio.sleep(3)

                # Check if content changed after waiting
                new_page_source = driver.page_source
                if len(new_page_source) != len(page_source):
                    logger.debug(
                        f"Page source changed after waiting: {len(page_source)} -> {len(new_page_source)} characters")

                    # Re-check for forms and selects
                    new_forms = driver.find_elements(By.TAG_NAME, "form")
                    new_selects = driver.find_elements(By.TAG_NAME, "select")
                    logger.debug(f"After waiting: {len(new_forms)} forms, {len(new_selects)} selects")

            except Exception as e:
                logger.debug(f"Error checking for JS-loaded content: {e}")


            try:
                cookies = driver.get_cookies()
                logger.debug(f"Current cookies: {len(cookies)} cookies")
                for cookie in cookies[:5]:  # First 5 cookies
                    logger.debug(
                        f"Cookie: {cookie.get('name', 'no name')} = {str(cookie.get('value', 'no value'))[:50]}")
            except Exception as e:
                logger.debug(f"Error getting cookies: {e}")


            try:
                iframes = driver.find_elements(By.TAG_NAME, "iframe")
                logger.debug(f"Found {len(iframes)} iframes")
                for i, iframe in enumerate(iframes):
                    iframe_src = iframe.get_attribute('src') or 'no src'
                    iframe_id = iframe.get_attribute('id') or 'no id'
                    logger.debug(f"Iframe {i}: src='{iframe_src}', id='{iframe_id}'")
            except Exception as e:
                logger.debug(f"Error checking iframes: {e}")


            navigation_selectors = [
                "nav", ".nav", ".navigation", ".menu",
                ".procedure", ".tramite", ".servicio",
                ".step", ".paso", ".wizard"
            ]

            for selector in navigation_selectors:
                try:
                    elements = driver.find_elements(By.CSS_SELECTOR, selector)
                    if elements:
                        logger.debug(f"Found {len(elements)} elements matching '{selector}'")
                        for i, elem in enumerate(elements[:3]):
                            elem_text = elem.text[:100] if elem.text else 'no text'
                            logger.debug(f"  {selector} {i}: {elem_text}")
                except Exception as e:
                    logger.debug(f"Error checking selector '{selector}': {e}")

            # Final summary
            logger.debug(f"=== END PAGE ANALYSIS for lot {lot.id} ===")

            # Detect common issues
            if len(page_source) < 1000:
                logger.warning(f"Page source is very short ({len(page_source)} chars) - possible loading issue")

            if "cloudflare" in page_lower:
                logger.warning("CloudFlare protection detected")

            if any(error in page_lower for error in ["access denied", "blocked", "403", "503"]):
                logger.warning("Access restriction detected")

            if not any(keyword in page_lower for keyword in ["tramite", "cita", "procedimiento"]):
                logger.warning("No Spanish government procedure keywords found - wrong page or loading issue")

        except Exception as e:
            logger.error(f"Error in enhanced page analysis: {e}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")

    async def _save_debug_screenshot(self, driver: webdriver.Chrome, lot: Lot, suffix: str = ""):
        """Save screenshot for debugging"""
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"screenshot_{lot.id}_{timestamp}{suffix}.png"
            driver.save_screenshot(filename)
            logger.debug(f"Screenshot saved: {filename}")
            return filename
        except Exception as e:
            logger.debug(f"Could not save screenshot: {e}")
            return None


    async def _fill_cita_form(self, driver: webdriver.Chrome, lot: Lot) -> bool:
        """Fill CITA form on the website with enhanced debugging"""
        try:
            wait = WebDriverWait(driver, 10)


            await self._save_debug_screenshot(driver, lot, "_initial")


            await self._log_available_options(driver, lot)


            logger.debug("Waiting for page to fully load...")
            await asyncio.sleep(5)


            logger.debug("Checking page again after waiting...")
            await self._log_available_options(driver, lot)


            page_title = driver.title.lower()
            current_url = driver.current_url.lower()

            if "seda.administracionespublicas.gob.es" not in current_url:
                logger.error(f"Not on expected domain. Current URL: {current_url}")
                return False


            procedure_selected = False



            if not procedure_selected:
                logger.error(f"Could not find procedure {lot.config.procedure}")
                await self._save_debug_screenshot(driver, lot, "_failed_procedure_selection")
                return False

            return True

        except Exception as e:
            logger.error(f"Error filling form for lot {lot.id}: {e}")
            await self._save_debug_screenshot(driver, lot, "_error")


            try:
                page_title = driver.title
                current_url = driver.current_url
                logger.error(f"Error context - Title: '{page_title}', URL: '{current_url}'")


                browser_logs = driver.get_log('browser')
                if browser_logs:
                    logger.debug("Browser console logs:")
                    for log_entry in browser_logs[-5:]:  # Last 5 entries
                        logger.debug(f"  {log_entry['level']}: {log_entry['message']}")

            except Exception as debug_error:
                logger.error(f"Error getting debug info: {debug_error}")

            return False


    def _matches_procedure(self, procedure: str, text: str) -> bool:
        """Check if text matches the desired procedure"""
        if not text:
            return False

        text_lower = text.lower()


        procedure_keywords = {
            'policia_extranjeria': ['policía', 'policia', 'extranjería', 'extranjeria'],
            'tie_first_time': ['tie', 'primera vez', 'expedición', 'expedicion', 'identidad extranjero'],
            'tie_renewal': ['tie', 'renovación', 'renovacion', 'identidad extranjero'],
            'nie_first_time': ['nie', 'primera vez', 'asignación', 'asignacion', 'número identidad'],
            'nie_renewal': ['nie', 'renovación', 'renovacion', 'número identidad']
        }

        keywords = procedure_keywords.get(procedure, [procedure])


        for keyword in keywords:
            if keyword.lower() in text_lower:
                return True

        return False

    async def _select_province_improved(self, driver: webdriver.Chrome, lot: Lot) -> bool:
        """Improved province selection logic"""
        try:
            province = lot.config.province
            logger.info(f"Selecting province: {province}")


            await asyncio.sleep(random.uniform(2, 4))


            try:
                province_select = driver.find_element(By.NAME, "provincia")
                options = province_select.find_elements(By.TAG_NAME, "option")

                for option in options:
                    if province.upper() in option.text.upper():
                        option.click()
                        logger.info(f"Selected province via dropdown: {province}")
                        return True
            except Exception as e:
                logger.debug(f"Dropdown method failed: {e}")


            try:
                province_links = driver.find_elements(
                    By.XPATH,
                    f"//a[contains(translate(text(), 'ÁÉÍÓÚÑ', 'AEIOUN'), '{province.upper()}')]"
                )

                if province_links:
                    province_links[0].click()
                    logger.info(f"Selected province via link: {province}")
                    return True
            except Exception as e:
                logger.debug(f"Link method failed: {e}")


            try:
                province_buttons = driver.find_elements(
                    By.XPATH,
                    f"//button[contains(text(), '{province}') or contains(@value, '{province}')]"
                )

                if province_buttons:
                    province_buttons[0].click()
                    logger.info(f"Selected province via button: {province}")
                    return True
            except Exception as e:
                logger.debug(f"Button method failed: {e}")


            try:
                province_input = driver.find_element(By.NAME, "txtProvincia")
                province_input.clear()
                province_input.send_keys(province)
                logger.info(f"Entered province in input field: {province}")
                return True
            except Exception as e:
                logger.debug(f"Input method failed: {e}")

            logger.error(f"Could not select province: {province}")
            return False

        except Exception as e:
            logger.error(f"Error selecting province: {e}")
            return False

    async def _click_continue_button(self, driver: webdriver.Chrome) -> bool:
        """Click continue/next button"""
        try:
            continue_selectors = [
                "//input[@value='SIGUIENTE' or @value='Siguiente']",
                "//button[contains(text(), 'Siguiente') or contains(text(), 'SIGUIENTE')]",
                "//input[@type='submit']",
                "//button[@type='submit']",
                "//a[contains(text(), 'Continuar') or contains(text(), 'CONTINUAR')]"
            ]

            for selector in continue_selectors:
                try:
                    button = driver.find_element(By.XPATH, selector)
                    if button.is_enabled():
                        button.click()
                        logger.info("Clicked continue button")
                        return True
                except Exception as e:
                    logger.debug(f"Continue button selector failed: {selector} - {e}")

            logger.error("Could not find continue button")
            return False

        except Exception as e:
            logger.error(f"Error clicking continue button: {e}")
            return False

    async def _click_submit_button(self, driver: webdriver.Chrome) -> bool:
        """Click submit button after filling form"""
        try:
            submit_selectors = [
                "//input[@value='ENVIAR' or @value='Enviar']",
                "//button[contains(text(), 'Enviar') or contains(text(), 'ENVIAR')]",
                "//input[@type='submit']",
                "//button[@type='submit']",
                "//input[@value='SOLICITAR CITA']",
                "//button[contains(text(), 'SOLICITAR CITA')]"
            ]

            for selector in submit_selectors:
                try:
                    button = driver.find_element(By.XPATH, selector)
                    if button.is_enabled():
                        button.click()
                        logger.info("Clicked submit button")
                        return True
                except Exception as e:
                    logger.debug(f"Submit button selector failed: {selector} - {e}")

            logger.error("Could not find submit button")
            return False

        except Exception as e:
            logger.error(f"Error clicking submit button: {e}")
            return False


    async def _fill_personal_data(self, driver: webdriver.Chrome, lot: Lot):

        client = lot.client_data
        wait = WebDriverWait(driver, 10)

        try:

            name_field = wait.until(EC.presence_of_element_located((By.NAME, "txtNombre")))
            name_field.clear()
            await asyncio.sleep(0.5)
            name_field.send_keys(client.first_name)


            surname_field = driver.find_element(By.NAME, "txtApellido1")
            surname_field.clear()
            await asyncio.sleep(0.5)
            surname_field.send_keys(client.last_name)


            if client.nie:
                try:
                    nie_field = driver.find_element(By.NAME, "txtIdCitado")
                    nie_field.clear()
                    await asyncio.sleep(0.5)
                    nie_field.send_keys(client.nie)
                except NoSuchElementException:
                    logger.warning(f"NIE field not found for lot {lot.id}")


            if client.birth_year:
                try:
                    year_field = driver.find_element(By.NAME, "txtAnnoCitado")
                    year_field.clear()
                    await asyncio.sleep(0.5)
                    year_field.send_keys(str(client.birth_year))
                except NoSuchElementException:
                    logger.warning(f"Birth year field not found for lot {lot.id}")


            if client.tie_expiry:
                try:
                    tie_field = driver.find_element(By.NAME, "txtFechaCaducidad")
                    tie_field.clear()
                    await asyncio.sleep(0.5)
                    tie_field.send_keys(client.tie_expiry.strftime("%d/%m/%Y"))
                except NoSuchElementException:
                    logger.warning(f"TIE expiry field not found for lot {lot.id}")


            if client.document_number:
                try:
                    doc_field = driver.find_element(By.NAME, "txtNumeroDocumento")
                    doc_field.clear()
                    await asyncio.sleep(0.5)
                    doc_field.send_keys(client.document_number)
                except NoSuchElementException:
                    logger.warning(f"Document number field not found for lot {lot.id}")


            phone_clean = lot.config.phone.replace('+34', '').replace(' ', '')
            phone_field = driver.find_element(By.NAME, "txtTelefonoCitado")
            phone_field.clear()
            await asyncio.sleep(0.5)
            phone_field.send_keys(phone_clean)


            email_field = driver.find_element(By.NAME, "txtEMail")
            email_field.clear()
            await asyncio.sleep(0.5)
            email_field.send_keys(lot.config.email)


            await asyncio.sleep(random.uniform(1, 3))

        except Exception as e:
            logger.error(f"Error filling personal data for lot {lot.id}: {e}")
            raise

    async def _solve_captcha(self, driver: webdriver.Chrome) -> bool:

        try:

            try:
                captcha_img = driver.find_element(By.ID, "captcha")
            except NoSuchElementException:
                try:
                    captcha_img = driver.find_element(By.CLASS_NAME, "captcha")
                except NoSuchElementException:

                    return True


            captcha_src = captcha_img.get_attribute('src')
            if not captcha_src:
                return True


            captcha_text = await self.captcha_solver.solve(captcha_src)
            if not captcha_text:
                logger.warning("Failed to solve captcha")
                return False


            captcha_field = driver.find_element(By.NAME, "captcha")
            captcha_field.clear()
            await asyncio.sleep(0.5)
            captcha_field.send_keys(captcha_text)

            logger.info(f"Captcha solved: {captcha_text}")
            return True

        except Exception as e:
            logger.error(f"Error solving captcha: {e}")
            return False

    async def _handle_sms_verification(self, driver: webdriver.Chrome, lot: Lot) -> bool:

        try:

            wait = WebDriverWait(driver, 15)


            try:
                sms_field = wait.until(
                    EC.presence_of_element_located((By.NAME, "txtCodigoVerificacion"))
                )
            except TimeoutException:

                logger.info(f"No SMS verification required for lot {lot.id}")
                return True


            logger.info(f"Waiting for SMS code for lot {lot.id} on phone {lot.config.phone}")
            sms_code = await self.sms_receiver.get_code(lot.config.phone, timeout=120)

            if not sms_code:
                logger.warning(f"No SMS code received for lot {lot.id}")
                return False


            sms_field.clear()
            await asyncio.sleep(0.5)
            sms_field.send_keys(sms_code)


            verify_btn = driver.find_element(By.XPATH, "//input[@value='VERIFICAR' or @value='Verificar']")
            verify_btn.click()

            await asyncio.sleep(3)


            try:
                error_element = driver.find_element(By.CLASS_NAME, "error")
                error_text = error_element.text
                if "error" in error_text.lower():
                    logger.error(f"SMS verification error for lot {lot.id}: {error_text}")
                    return False
            except NoSuchElementException:
                pass

            logger.info(f"SMS verification successful for lot {lot.id}")
            return True

        except Exception as e:
            logger.error(f"Error handling SMS verification for lot {lot.id}: {e}")
            return False

    async def _check_available_dates(self, driver: webdriver.Chrome, lot: Lot) -> List[Dict]:

        try:
            available_dates = []
            wait = WebDriverWait(driver, 10)


            try:

                calendar = wait.until(
                    EC.presence_of_element_located((By.CLASS_NAME, "calendario"))
                )
            except TimeoutException:

                try:
                    calendar = driver.find_element(By.ID, "calendar")
                except NoSuchElementException:
                    logger.warning(f"No calendar found for lot {lot.id}")
                    return []


            date_selectors = [
                ".available-date",
                ".dia-disponible",
                ".fecha-libre",
                "td.available",
                "a.date-available"
            ]

            available_elements = []
            for selector in date_selectors:
                try:
                    elements = driver.find_elements(By.CSS_SELECTOR, selector)
                    if elements:
                        available_elements = elements
                        break
                except:
                    continue

            if not available_elements:

                available_elements = driver.find_elements(
                    By.XPATH, "//td[@onclick or @data-date]//a[not(contains(@class, 'disabled'))]"
                )

            for element in available_elements:
                try:

                    date_str = element.get_attribute('data-date') or element.get_attribute('title')
                    time_str = element.get_attribute('data-time') or "09:00"  # Default time
                    office = element.get_attribute('data-office') or lot.config.offices[
                        0] if lot.config.offices else "Unknown"

                    if not date_str:

                        date_str = element.text.strip()


                    if date_str:

                        date_formats = [
                            "%Y-%m-%d",
                            "%d/%m/%Y",
                            "%d.%m.%Y",
                            "%d-%m-%Y"
                        ]

                        cita_date = None
                        for fmt in date_formats:
                            try:
                                if ' ' in date_str:
                                    date_part = date_str.split()[0]
                                else:
                                    date_part = date_str

                                parsed_date = datetime.strptime(date_part, fmt).date()
                                cita_date = datetime.combine(parsed_date, datetime.strptime(time_str, "%H:%M").time())
                                break
                            except ValueError:
                                continue

                        if cita_date and (lot.config.date_range_start <= cita_date.date() <= lot.config.date_range_end):
                            available_dates.append({
                                'date': cita_date,
                                'office': office,
                                'element': element,
                                'raw_date': date_str
                            })

                except Exception as e:
                    logger.warning(f"Error parsing date element: {e}")
                    continue

            logger.info(f"Found {len(available_dates)} available dates for lot {lot.id}")
            return available_dates

        except Exception as e:
            logger.error(f"Error checking available dates for lot {lot.id}: {e}")
            return []

    async def _book_cita(self, driver: webdriver.Chrome, lot: Lot, date_info: Dict) -> Optional[CitaResult]:

        try:
            logger.info(f"Attempting to book CITA for lot {lot.id} on {date_info['date']}")

            # Click on the available date
            date_info['element'].click()
            await asyncio.sleep(random.uniform(1, 3))

            # Look for time selection if needed
            try:
                time_elements = driver.find_elements(By.CLASS_NAME, "time-slot")
                if time_elements:

                    time_elements[0].click()
                    await asyncio.sleep(1)
            except:
                pass


            try:
                office_elements = driver.find_elements(By.NAME, "oficina")
                if office_elements and lot.config.offices:
                    for office_elem in office_elements:
                        if lot.config.offices[0] in office_elem.get_attribute('value'):
                            office_elem.click()
                            break
            except:
                pass

            # Confirm booking
            confirm_selectors = [
                "//input[@value='CONFIRMAR CITA']",
                "//input[@value='Confirmar Cita']",
                "//button[contains(text(), 'Confirmar')]",
                "//input[@type='submit' and contains(@value, 'CONFIRMAR')]"
            ]

            confirm_btn = None
            for selector in confirm_selectors:
                try:
                    confirm_btn = WebDriverWait(driver, 5).until(
                        EC.element_to_be_clickable((By.XPATH, selector))
                    )
                    break
                except TimeoutException:
                    continue

            if not confirm_btn:
                logger.error(f"Confirm button not found for lot {lot.id}")
                return None

            confirm_btn.click()
            await asyncio.sleep(random.uniform(2, 5))


            confirmation_code = await self._extract_confirmation_code(driver)
            if not confirmation_code:
                logger.error(f"No confirmation code found for lot {lot.id}")
                return None

            logger.info(f"CITA booked successfully for lot {lot.id}: {confirmation_code}")

            return CitaResult(
                date=date_info['date'],
                time=date_info['date'].strftime('%H:%M'),
                office=date_info['office'],
                verification_code=confirmation_code,
                lot_id=lot.id
            )

        except Exception as e:
            logger.error(f"Error booking CITA for lot {lot.id}: {e}")
            return None

    async def _extract_confirmation_code(self, driver: webdriver.Chrome) -> Optional[str]:
        """Extract confirmation code from success page"""
        try:
            # Look for confirmation code in various possible locations
            code_selectors = [
                "//span[contains(text(), 'Localizador')]/following-sibling::span",
                "//td[contains(text(), 'Localizador')]/following-sibling::td",
                "//div[@class='confirmation-code']",
                "//strong[contains(@class, 'code')]",
                "//span[@class='codigo']",
                "//div[contains(@class, 'resultado')]//strong",
                "//p[contains(text(), 'Su cita')]/strong"
            ]

            for selector in code_selectors:
                try:
                    element = driver.find_element(By.XPATH, selector)
                    code = element.text.strip()
                    if code and len(code) >= 6:  # Reasonable code length
                        return code
                except:
                    continue


            page_source = driver.page_source


            import re
            patterns = [
                r'Localizador[:\s]+([A-Z0-9]{6,15})',
                r'C[óo]digo[:\s]+([A-Z0-9]{6,15})',
                r'Confirmaci[óo]n[:\s]+([A-Z0-9]{6,15})',
                r'CITA[:\s]+([A-Z0-9]{6,15})',
                r'([A-Z0-9]{8,12})'
            ]

            for pattern in patterns:
                matches = re.findall(pattern, page_source, re.IGNORECASE)
                if matches:
                    return matches[0]


            prominent_selectors = [
                "h2", "h3", "strong", "b", ".highlight", ".important"
            ]

            for selector in prominent_selectors:
                try:
                    elements = driver.find_elements(By.CSS_SELECTOR, selector)
                    for elem in elements:
                        text = elem.text.strip()
                        if re.match(r'^[A-Z0-9]{6,15}$', text):
                            return text
                except:
                    continue

            return None

        except Exception as e:
            logger.error(f"Error extracting confirmation code: {e}")
            return None

    async def _handle_cita_found(self, lot: Lot, result: CitaResult):

        try:

            await self.db.mark_cita_caught(
                lot.id,
                result.date,
                result.verification_code,
                lot.proxy_id or "unknown"
            )

            logger.info(f"CITA caught for lot {lot.id}: {result.verification_code}")


            await self.notification_queue.put({
                'type': 'cita_found',
                'lot': lot,
                'result': result
            })

        except Exception as e:
            logger.error(f"Error handling found CITA for lot {lot.id}: {e}")

    async def _handle_hunt_error(self, lot: Lot, error_message: str):

        try:
            # Increment attempt counter
            lot.attempts += 1

            # Check for specific error types
            if "error 5" in error_message.lower():
                await self.resource_manager.ban_phone(lot.config.phone, 5)
                error_message += " (Phone banned for 24h)"
            elif "error 6" in error_message.lower():
                await self.resource_manager.ban_phone(lot.config.phone, 6)
                error_message += " (Phone banned for 30 days)"

            # Update lot with error
            if lot.attempts >= config.MAX_RETRIES:
                await self.db.update_lot_status(lot.id, LotStatus.ERROR, error_message)
                logger.error(f"Lot {lot.id} failed after {config.MAX_RETRIES} attempts")

                # Notify about failed lot
                await self.notification_queue.put({
                    'type': 'lot_failed',
                    'lot': lot,
                    'error': error_message
                })
            else:
                # Just log the error but keep trying
                logger.warning(f"Attempt {lot.attempts} failed for lot {lot.id}: {error_message}")

        except Exception as e:
            logger.error(f"Error handling hunt error for lot {lot.id}: {e}")

    async def _notification_processor(self):

        while self.running:
            try:
                # Get notification from queue
                notification = await asyncio.wait_for(
                    self.notification_queue.get(),
                    timeout=5.0
                )

                # Process based on type
                if notification['type'] == 'cita_found':
                    await self._send_cita_notification(notification['lot'], notification['result'])
                elif notification['type'] == 'lot_failed':
                    await self._send_error_notification(notification['lot'], notification['error'])

            except asyncio.TimeoutError:
                continue
            except Exception as e:
                logger.error(f"Error processing notification: {e}")

    async def _send_cita_notification(self, lot: Lot, result: CitaResult):


        logger.info(f"CITA notification queued for lot {lot.id}")

    async def _send_error_notification(self, lot: Lot, error: str):

        logger.info(f"Error notification queued for lot {lot.id}: {error}")

    async def get_notification(self) -> Optional[Dict]:

        try:
            return await asyncio.wait_for(self.notification_queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            return None

    async def _detect_site_changes(self, driver: webdriver.Chrome) -> bool:

        try:
            # Check for key elements that should always be present
            key_elements = [
                "input[name='txtNombre']",
                "input[name='txtApellido1']",
                "input[name='txtTelefonoCitado']",
                "input[name='txtEMail']"
            ]

            missing_elements = []
            for selector in key_elements:
                try:
                    driver.find_element(By.CSS_SELECTOR, selector)
                except NoSuchElementException:
                    missing_elements.append(selector)

            if missing_elements:
                logger.warning(f"Site structure may have changed. Missing elements: {missing_elements}")
                return True

            return False

        except Exception as e:
            logger.error(f"Error detecting site changes: {e}")
            return False

    async def _handle_anti_bot_measures(self, driver: webdriver.Chrome) -> bool:

        try:
            # Check for CloudFlare protection
            if "cloudflare" in driver.page_source.lower():
                logger.warning("CloudFlare protection detected")
                await asyncio.sleep(10)  # Wait for CloudFlare to pass

            # Check for bot detection messages
            bot_indicators = [
                "bot detected",
                "automated traffic",
                "suspicious activity",
                "access denied",
                "blocked"
            ]

            page_text = driver.page_source.lower()
            for indicator in bot_indicators:
                if indicator in page_text:
                    logger.warning(f"Anti-bot measure detected: {indicator}")
                    return False

            # Random human-like actions
            await self._simulate_human_behavior(driver)

            return True

        except Exception as e:
            logger.error(f"Error handling anti-bot measures: {e}")
            return False

    async def _simulate_human_behavior(self, driver: webdriver.Chrome):

        try:
            # Random mouse movements
            driver.execute_script("""
                var event = new MouseEvent('mousemove', {
                    'view': window,
                    'bubbles': true,
                    'cancelable': true,
                    'clientX': Math.floor(Math.random() * window.innerWidth),
                    'clientY': Math.floor(Math.random() * window.innerHeight)
                });
                document.dispatchEvent(event);
            """)

            # Random scroll
            if random.random() < 0.3:  # 30% chance
                scroll_y = random.randint(100, 500)
                driver.execute_script(f"window.scrollBy(0, {scroll_y});")
                await asyncio.sleep(random.uniform(0.5, 1.5))

            # Random delay
            await asyncio.sleep(random.uniform(1, 3))

        except Exception as e:
            logger.debug(f"Error simulating human behavior: {e}")

    async def _check_for_maintenance(self, driver: webdriver.Chrome) -> bool:

        try:
            maintenance_indicators = [
                "mantenimiento",
                "maintenance",
                "no disponible",
                "temporalmente fuera de servicio",
                "service unavailable"
            ]

            page_text = driver.page_source.lower()
            for indicator in maintenance_indicators:
                if indicator in page_text:
                    logger.info("Site is under maintenance")
                    return True

            return False

        except Exception as e:
            logger.error(f"Error checking maintenance: {e}")
            return False

    async def _retry_with_new_resources(self, lot: Lot) -> bool:

        try:
            # Get new phone
            new_phone = await self.resource_manager.get_available_phone()
            if not new_phone:
                logger.warning(f"No new phone available for lot {lot.id}")
                return False

            # Get new email
            new_email = await self.resource_manager.generate_email()

            # Update lot resources
            lot.config.phone = new_phone
            lot.config.email = new_email

            # Update in database
            async with self.db.pool.acquire() as conn:
                await conn.execute("""
                    UPDATE lots 
                    SET config = jsonb_set(
                        jsonb_set(config, '{phone}', $1),
                        '{email}', $2
                    )
                    WHERE id = $3
                """, f'"{new_phone}"', f'"{new_email}"', lot.id)

            logger.info(f"Updated resources for lot {lot.id}: new phone {new_phone}")
            return True

        except Exception as e:
            logger.error(f"Error updating resources for lot {lot.id}: {e}")
            return False

    async def _validate_form_data(self, lot: Lot) -> bool:

        try:
            client = lot.client_data
            config_data = lot.config

            # Check required fields
            if not client.first_name or not client.last_name:
                logger.error(f"Missing name data for lot {lot.id}")
                return False

            if not config_data.phone or not config_data.email:
                logger.error(f"Missing contact data for lot {lot.id}")
                return False

            if not config_data.province or not config_data.procedure:
                logger.error(f"Missing procedure/province data for lot {lot.id}")
                return False

            # Validate date range
            if config_data.date_range_start >= config_data.date_range_end:
                logger.error(f"Invalid date range for lot {lot.id}")
                return False

            # Check if date range is still valid
            today = datetime.now().date()
            if config_data.date_range_end < today:
                logger.error(f"Date range expired for lot {lot.id}")
                return False

            return True

        except Exception as e:
            logger.error(f"Error validating form data for lot {lot.id}: {e}")
            return False

    async def _log_hunt_attempt(self, lot: Lot, result: str, details: str = ""):

        try:
            async with self.db.pool.acquire() as conn:
                await conn.execute("""
                    INSERT INTO hunt_logs (lot_id, attempt_time, result, details, proxy_id)
                    VALUES ($1, NOW(), $2, $3, $4)
                """, lot.id, result, details, lot.proxy_id)

        except Exception as e:
            logger.debug(f"Error logging hunt attempt: {e}")

    async def force_hunt_lot(self, lot_id: str) -> bool:

        try:
            lot = await self.db.get_lot(lot_id)
            if not lot:
                return False

            if lot.status != LotStatus.ACTIVE:
                logger.warning(f"Cannot force hunt lot {lot_id} with status {lot.status}")
                return False

            # Add to priority queue
            await self.notification_queue.put({
                'type': 'priority_hunt',
                'lot': lot
            })

            return True

        except Exception as e:
            logger.error(f"Error force hunting lot {lot_id}: {e}")
            return False

    async def get_hunt_statistics(self) -> Dict:

        try:
            async with self.db.pool.acquire() as conn:
                stats = await conn.fetchrow("""
                    SELECT 
                        COUNT(*) FILTER (WHERE status = 'active') as active_hunts,
                        COUNT(*) FILTER (WHERE status = 'caught' AND completed_at >= CURRENT_DATE) as caught_today,
                        COUNT(*) FILTER (WHERE status = 'error' AND completed_at >= CURRENT_DATE) as errors_today,
                        AVG(EXTRACT(EPOCH FROM (completed_at - started_at))/60) FILTER (WHERE status = 'caught') as avg_hunt_time_minutes
                    FROM lots
                """)

            return {
                'active_hunts': stats['active_hunts'] or 0,
                'caught_today': stats['caught_today'] or 0,
                'errors_today': stats['errors_today'] or 0,
                'avg_hunt_time': round(stats['avg_hunt_time_minutes'] or 0, 2),
                'success_rate': round(
                    (stats['caught_today'] or 0) / max((stats['caught_today'] or 0) + (stats['errors_today'] or 0),
                                                       1) * 100, 2)
            }

        except Exception as e:
            logger.error(f"Error getting hunt statistics: {e}")
            return {}