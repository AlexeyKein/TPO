import json
from locust import HttpUser, task, between, events
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BMC_URL  = "https://127.0.0.1:2443"
USERNAME = "root"
PASSWORD = "0penBmc"


# ============================================================
# КЛАСС 1: Нагрузка на OpenBMC API (Redfish)
# ============================================================

class OpenBMCUser(HttpUser):
    """Пользователь, работающий с Redfish API OpenBMC."""
    host = BMC_URL
    wait_time = between(1, 3)  # пауза между запросами

    def on_start(self):
        """Логин при старте пользователя — получаем токен сессии."""
        self.client.verify = False
        self.client.auth = (USERNAME, PASSWORD)
        self.client.headers.update({"Content-Type": "application/json"})

        # Создаём сессию
        r = self.client.post(
            "/redfish/v1/SessionService/Sessions",
            json={"UserName": USERNAME, "Password": PASSWORD},
            name="POST /Sessions"
        )
        if r.status_code in (200, 201):
            token = r.headers.get("X-Auth-Token")
            if token:
                self.client.headers.update({"X-Auth-Token": token})

    @task(3)
    def get_system_info(self):
        """Получить информацию о системе."""
        with self.client.get(
            "/redfish/v1/Systems/system",
            name="GET /Systems/system",
            catch_response=True
        ) as response:
            if response.status_code == 200:
                data = response.json()
                if "PowerState" not in data:
                    response.failure("Нет PowerState в ответе")
                else:
                    response.success()
            else:
                response.failure(f"HTTP {response.status_code}")

    @task(1)
    def get_power_state(self):
        """Получить состояние питания."""
        with self.client.get(
            "/redfish/v1/Systems/system",
            name="GET /Systems/system (power)",
            catch_response=True
        ) as response:
            if response.status_code == 200:
                power = response.json().get("PowerState")
                if power:
                    response.success()
                else:
                    response.failure("Нет PowerState")
            else:
                response.failure(f"HTTP {response.status_code}")

    @task(1)
    def get_chassis(self):
        """Получить список chassis."""
        self.client.get("/redfish/v1/Chassis", name="GET /Chassis")


# ============================================================
# КЛАСС 2: Нагрузка на публичное API (JSONPlaceholder + wttr.in)
# ============================================================

class PublicAPIUser(HttpUser):
    """Пользователь, работающий с публичными API."""
    host = "https://jsonplaceholder.typicode.com"
    wait_time = between(1, 2)

    @task(3)
    def get_posts(self):
        """Список постов на JSONPlaceholder."""
        self.client.get("/posts", name="GET /posts (jsonplaceholder)")

    @task(1)
    def get_post(self):
        """Один пост."""
        self.client.get("/posts/1", name="GET /posts/1 (jsonplaceholder)")


class WttrUser(HttpUser):
    """Пользователь, работающий с API погоды wttr.in."""
    host = "https://wttr.in"
    wait_time = between(2, 5)

    @task
    def get_weather(self):
        """Погода в Новосибирске."""
        self.client.get(
            "/Novosibirsk?format=j1",
            name="GET /Novosibirsk (wttr.in)"
        )