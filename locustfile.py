import os
import random
from urllib.parse import quote

from locust import HttpUser
from locust import between
from locust import task

API_HOST = os.getenv("LOCUST_API_HOST", "http://localhost:8000").rstrip("/")
AUTH_HOST = os.getenv("LOCUST_AUTH_HOST", "http://localhost:8007").rstrip("/")
PAYMENT_HOST = os.getenv("LOCUST_PAYMENT_HOST", "http://localhost:8008").rstrip("/")
USER_KEYSPACE = max(10, int(os.getenv("LOCUST_USER_KEYSPACE", "250")))


def _trace_id(user_id: str, stage: str) -> str:
    suffix = random.randint(1000, 9999)
    return f"locust-{stage}-{user_id}-{suffix}"


class DistributedSystemUser(HttpUser):
    wait_time = between(0.5, 2.0)
    host = API_HOST

    def on_start(self) -> None:
        self.user_id = str(random.randint(1, USER_KEYSPACE))
        self.key = f"locust-user:{self.user_id}"
        seed_trace = _trace_id(self.user_id, "seed")
        self.client.put(
            f"/seed/{quote(self.key, safe='')}",
            json={"value": f"premium-{self.user_id}"},
            headers={"x-trace-id": seed_trace},
            name="/seed/[user-key]",
        )

    @task(3)
    def login_flow(self) -> None:
        trace_id = _trace_id(self.user_id, "login")
        self.client.get(
            f"{AUTH_HOST}/auth/validate/{quote(self.key, safe='')}",
            headers={"x-trace-id": trace_id},
            name="auth/validate",
        )

    @task(5)
    def fetch_data_flow(self) -> None:
        trace_id = _trace_id(self.user_id, "fetch")
        self.client.get(
            f"/items/{quote(self.key, safe='')}",
            headers={"x-trace-id": trace_id},
            name="/items/[user-key]",
        )

    @task(2)
    def payment_flow(self) -> None:
        trace_id = _trace_id(self.user_id, "payment")
        self.client.get(
            f"{PAYMENT_HOST}/payments/process/{quote(self.key, safe='')}",
            headers={"x-trace-id": trace_id},
            name="payments/process",
        )
