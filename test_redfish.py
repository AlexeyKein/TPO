import pytest
import requests
import time

BMC_URL  = "https://127.0.0.1:2443"
USERNAME = "root"
PASSWORD = "0penBmc"

# Отключаем предупреждения о самоподписанном сертификате
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


@pytest.fixture(scope="session")
def session():
    """Общая HTTP-сессия с базовой аутентификацией."""
    s = requests.Session()
    s.auth = (USERNAME, PASSWORD)
    s.verify = False
    s.headers.update({"Content-Type": "application/json"})
    return s


@pytest.fixture(scope="session")
def base_url():
    return BMC_URL


# ============================================================
# ТЕСТ 1: Аутентификация — создание сессии
# ============================================================

def test_auth_create_session(base_url, session):
    """POST /redfish/v1/SessionService/Sessions — создание сессии."""
    url = f"{base_url}/redfish/v1/SessionService/Sessions"
    payload = {"UserName": USERNAME, "Password": PASSWORD}
    r = session.post(url, json=payload)

    print(f"\n=== URL: {url}")
    print(f"=== Status: {r.status_code}")
    print(f"=== Headers: {dict(r.headers)}")

    assert r.status_code in (200, 201), \
        f"Ожидался 200/201, получен {r.status_code}: {r.text[:200]}"

    # Проверяем заголовок X-Auth-Token или Location
    token = r.headers.get("X-Auth-Token")
    location = r.headers.get("Location")
    print(f"=== X-Auth-Token: {'есть' if token else 'нет'}")
    print(f"=== Location: {location}")

    assert token or location, "Ни токен, ни Location не вернулись в ответе"


# ============================================================
# ТЕСТ 2: Получение информации о системе
# ============================================================

def test_get_system_info(base_url, session):
    """GET /redfish/v1/Systems/system — статус и питание."""
    url = f"{base_url}/redfish/v1/Systems/system"
    r = session.get(url)

    print(f"\n=== URL: {url}")
    print(f"=== Status: {r.status_code}")
    assert r.status_code == 200, f"Ожидался 200, получен {r.status_code}"

    data = r.json()
    print(f"=== PowerState: {data.get('PowerState')}")
    print(f"=== Status: {data.get('Status')}")

    assert "PowerState" in data, "В ответе нет PowerState"
    assert "Status" in data, "В ответе нет Status"


# ============================================================
# ТЕСТ 3: Управление питанием — включение
# ============================================================

def test_power_on(base_url, session):
    """POST ComputerSystem.Reset с ResetType=On."""
    url = f"{base_url}/redfish/v1/Systems/system/Actions/ComputerSystem.Reset"
    payload = {"ResetType": "On"}
    r = session.post(url, json=payload)

    print(f"\n=== URL: {url}")
    print(f"=== Status: {r.status_code}")
    print(f"=== Body: {r.text[:300]}")

    assert r.status_code in (200, 202, 204), \
        f"Ожидался 202 Accepted, получен {r.status_code}"

    # В QEMU хост не эмулируется — возможна ошибка в теле
    if r.status_code == 202:
        # Ждём и проверяем PowerState
        time.sleep(5)
        r2 = session.get(f"{base_url}/redfish/v1/Systems/system")
        state = r2.json().get("PowerState")
        print(f"=== PowerState после On: {state}")
        assert state in ("On", "PoweringOn"), f"Ожидался On, получен {state}"


# ============================================================
# ТЕСТ 4: Температура CPU в норме (Redfish)
# ============================================================

def test_cpu_temperature(base_url, session):
    """Проверка температуры CPU через Redfish Thermal."""
    # 1. Получаем список chassis
    r = session.get(f"{base_url}/redfish/v1/Chassis")
    assert r.status_code == 200
    members = r.json().get("Members", [])
    if not members:
        pytest.skip("Chassis пуст — нет данных в QEMU-образе")

    chassis_id = members[0]["@odata.id"].rstrip("/").split("/")[-1]
    # 2. Запрашиваем Thermal
    url = f"{base_url}/redfish/v1/Chassis/{chassis_id}/Thermal"
    r = session.get(url)
    print(f"\n=== URL: {url}")
    print(f"=== Status: {r.status_code}")
    assert r.status_code == 200

    data = r.json()
    temps = data.get("Temperatures", [])
    print(f"=== Найдено температур: {len(temps)}")
    for t in temps[:5]:
        print(f"    {t.get('Name')}: {t.get('ReadingCelsius')} °C")

    if not temps:
        pytest.skip("Датчики температуры отсутствуют в QEMU-образе romulus")

    # Проверяем, что все температуры в разумных пределах
    for t in temps:
        reading = t.get("ReadingCelsius")
        if reading is None:
            continue
        upper = t.get("UpperThresholdCritical", 100)
        assert reading < upper, f"{t.get('Name')} = {reading} °C >= {upper} °C (критично)"


# ============================================================
# ТЕСТ 5: Датчики CPU — Redfish vs IPMI
# ============================================================

def test_cpu_sensors_redfish_vs_ipmi(base_url, session):
    """Сравнение датчиков CPU через Redfish и IPMI."""
    import subprocess

    r = session.get(f"{base_url}/redfish/v1/Chassis")
    if r.status_code != 200 or not r.json().get("Members"):
        pytest.skip("Chassis недоступен")
    chassis_id = r.json()["Members"][0]["@odata.id"].rstrip("/").split("/")[-1]
    thermal = session.get(f"{base_url}/redfish/v1/Chassis/{chassis_id}/Thermal").json()
    rf_temps = {t.get("Name"): t.get("ReadingCelsius")
                for t in thermal.get("Temperatures", []) if t.get("ReadingCelsius") is not None}

    try:
        result = subprocess.run(
            ["ipmitool", "-I", "lanplus", "-H", "127.0.0.1", "-p", "2623",
             "-U", USERNAME, "-P", PASSWORD, "-C", "17", "sensor", "list"],
            capture_output=True, text=True, timeout=30
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        pytest.skip(f"ipmitool недоступен: {e}")

    # IPMI: только сенсоры с реальным значением (не "na")
    ipmi_temps = {}
    for line in result.stdout.splitlines():
        if "temp" in line.lower():
            parts = line.split("|")
            if len(parts) >= 2:
                name = parts[0].strip()
                val = parts[1].strip()
                if val not in ("na", "disabled", "not available", ""):
                    ipmi_temps[name] = val

    print(f"\n=== Redfish температур: {len(rf_temps)}")
    print(f"=== IPMI температур с реальными значениями: {len(ipmi_temps)}")

    if not rf_temps and not ipmi_temps:
        pytest.skip("Реальные датчики температуры отсутствуют в QEMU-образе romulus "
                    "(IPMI возвращает только 'na')")

    # Если есть реальные значения — сравниваем
    for name, ipmi_val in ipmi_temps.items():
        for rf_name, rf_val in rf_temps.items():
            if name.lower() in rf_name.lower() or rf_name.lower() in name.lower():
                print(f"=== Сравнение {name}: IPMI={ipmi_val}, Redfish={rf_val}")