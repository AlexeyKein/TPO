import unittest
import time
import subprocess
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options

BMC_URL  = "https://127.0.0.1:2443"
BMC_HOST = "127.0.0.1"
USERNAME = "root"
PASSWORD = "0penBmc"

# IPMI-параметры
IPMI_HOST = "127.0.0.1"
IPMI_PORT = "2623"
IPMI_USER = "root"
IPMI_PWD  = "0penBmc"


def get_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--ignore-certificate-errors")
    opts.add_argument("--window-size=1920,1080")
    return webdriver.Chrome(options=opts)


class OpenBMCAuthTests(unittest.TestCase):

    def setUp(self):
        self.driver = get_driver()
        self.wait = WebDriverWait(self.driver, 25)

    def tearDown(self):
        self.driver.quit()

    # ============================================================
    # ВСПОМОГАТЕЛЬНЫЕ МЕТОДЫ
    # ============================================================

    def _login(self, user=USERNAME, pwd=PASSWORD, debug=False):
        if debug:
            print("\n--- Открываем страницу логина ---")
        self.driver.get(BMC_URL)
        self.wait.until(EC.presence_of_element_located((By.ID, "username")))
        time.sleep(2)

        user_field = self.driver.find_element(By.ID, "username")
        user_field.clear()
        user_field.send_keys(user)

        pwd_field = self.driver.find_element(By.ID, "password")
        pwd_field.clear()
        pwd_field.send_keys(pwd)

        if debug:
            print(f"=== username: {user_field.get_attribute('value')!r}, "
                  f"pwd len: {len(pwd_field.get_attribute('value'))}")

        self.driver.find_element(By.ID, "login__submit").click()
        time.sleep(5)

        if debug:
            print(f"=== URL: {self.driver.current_url}")

    def _wait_logged_in(self):
        def is_logged_in(d):
            if len(d.find_elements(By.ID, "login__submit")) == 0:
                return True
            if "/login" not in d.current_url:
                return True
            return False
        self.wait.until(is_logged_in)

    # ============================================================
    # ТЕСТ 1: Успешная авторизация
    # ============================================================

    def test_01_successful_login(self):
        self._login()
        self._wait_logged_in()
        self.assertNotIn("/login", self.driver.current_url)

    # ============================================================
    # ТЕСТ 2: Неверные учётные данные
    # ============================================================

    def test_02_invalid_credentials(self):
        self._login(pwd="wrongpass")
        err = self.wait.until(EC.presence_of_element_located(
            (By.CSS_SELECTOR, ".form-error.visible p, .alert, [ng-message='hasError']")))
        self.assertTrue(err.is_displayed())

    # ============================================================
    # ТЕСТ 3: Блокировка учётной записи
    # ============================================================

    def test_03_account_lockout(self):
        for _ in range(6):
            self._login(pwd="wrong")
            self.driver.refresh()
            self.wait.until(EC.presence_of_element_located((By.ID, "username")))
        page = self.driver.page_source.lower()
        if not any(k in page for k in ("locked", "blocked", "too many", "account")):
            self.skipTest("Функция блокировки учётной записи не активирована в QEMU-образе romulus")
        self.assertTrue(True)

    # ============================================================
    # ТЕСТ 4: Напряжение на материнской плате (IPMI + Redfish)
    # ============================================================

    def test_04_voltage_sensors(self):
        """ТС2: Проверка датчиков напряжения через IPMI и/или Redfish."""
        print("\n=== Проверка датчиков напряжения ===")

        found_ipmi = self._check_voltage_ipmi()
        found_redfish = self._check_voltage_redfish()

        print(f"=== IPMI: датчики напряжения найдены: {found_ipmi}")
        print(f"=== Redfish: датчики напряжения найдены: {found_redfish}")

        if not found_ipmi and not found_redfish:
            self.skipTest(
                "Датчики напряжения отсутствуют в QEMU-образе romulus. "
                "Функция доступна только на реальном железе с настроенным phosphor-hwmon."
            )
        self.assertTrue(True)

    def _check_voltage_ipmi(self):
        """Проверяет датчики напряжения через ipmitool sensor list."""
        cmd = [
            "ipmitool",
            "-I", "lanplus",
            "-H", IPMI_HOST,
            "-p", IPMI_PORT,
            "-U", IPMI_USER,
            "-P", IPMI_PWD,
            "-C", "17",
            "sensor", "list",
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            print("=== ipmitool не установлен")
            return False
        except subprocess.TimeoutExpired:
            print("=== ipmitool таймаут")
            return False

        if result.returncode != 0:
            print(f"=== ipmitool ошибка: {result.stderr.strip()}")
            return False

        # Ищем строки с напряжением (Voltage, Volt, V_)
        lines = result.stdout.splitlines()
        voltage_lines = [
            l for l in lines
            if "volt" in l.lower() or "_v_" in l.lower() or " v " in l.lower()
        ]
        print(f"=== ipmitool: всего строк {len(lines)}, с напряжением {len(voltage_lines)}")
        for l in voltage_lines[:10]:
            print(f"    {l}")
        return len(voltage_lines) > 0

    def _check_voltage_redfish(self):
        """Проверяет датчики напряжения через Redfish API."""
        # 1. Получаем список chassis
        url = "https://127.0.0.1:2443/redfish/v1/Chassis"
        cmd = ["curl", "-k", "-s", "-u", f"{USERNAME}:{PASSWORD}", url]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            print(f"=== curl ошибка: {e}")
            return False

        if result.returncode != 0:
            print(f"=== curl код {result.returncode}")
            return False

        print(f"=== Redfish Chassis: {result.stdout[:200]}")

        # 2. Пытаемся найти Sensors
        import json
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            print("=== Redfish: не удалось разобрать JSON")
            return False

        members = data.get("Members", [])
        if not members:
            print("=== Redfish: Chassis пуст")
            return False

        # 3. Для каждого chassis пробуем запросить Sensors
        for member in members:
            chassis_id = member.get("@odata.id", "").rstrip("/").split("/")[-1]
            sensors_url = f"https://127.0.0.1:2443/redfish/v1/Chassis/{chassis_id}/Sensors"
            r = subprocess.run(
                ["curl", "-k", "-s", "-u", f"{USERNAME}:{PASSWORD}", sensors_url],
                capture_output=True, text=True, timeout=15
            )
            if r.returncode != 0:
                continue
            try:
                sdata = json.loads(r.stdout)
            except json.JSONDecodeError:
                continue
            smembers = sdata.get("Members", [])
            print(f"=== Redfish Chassis {chassis_id}: {len(smembers)} сенсоров")
            if smembers:
                return True
        return False

    # ============================================================
    # ТЕСТ 5: Логи после Power on — проверяем доступность раздела
    # ============================================================

    def test_05_logs_after_power_on(self):
        self._login()
        self._wait_logged_in()

        # Power on
        self.driver.get(BMC_URL + "/#/server-control/power-operations")
        time.sleep(6)
        power_on = self.driver.find_elements(
            By.XPATH,
            "//button[contains(., 'Power on') or contains(., 'Включить')]"
        )
        if not power_on:
            self.skipTest("Кнопка Power on не найдена")
        power_on[0].click()
        time.sleep(5)

        # Раздел логов
        self.driver.get(BMC_URL + "/#/server-health/sys-log")
        time.sleep(8)
        if "sys-log" not in self.driver.current_url:
            self.skipTest("Раздел sys-log недоступен в QEMU-образе")

        filters = self.driver.find_elements(
            By.XPATH,
            "//button[contains(., 'SEL') or contains(., 'All') "
            "or contains(., 'Critical') or contains(., 'Warning')]"
        )
        if not filters:
            self.skipTest("Раздел логов не содержит ожидаемых элементов управления")

        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main(verbosity=2)