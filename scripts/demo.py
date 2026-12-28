"""Verify the local trace and payment incident workflow."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
API = "http://127.0.0.1:8000"
PAYMENT = "http://127.0.0.1:8008"
PROCESSOR = "http://127.0.0.1:8003"
RCA = "http://127.0.0.1:8005"
OPENER = build_opener(ProxyHandler({}))


def request(base, route, *, body=None, trace=None):
    headers = {"X-Trace-ID": trace} if trace else {}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with OPENER.open(Request(base + route, data=data, headers=headers), timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def wait_for(check, timeout, description):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for {description}")


def verify():
    for port in range(8000, 8010):
        service = f"http://127.0.0.1:{port}"
        wait_for(lambda: request(service, "/health")[0] == 200, 30, "service health")
    pipeline = request(PROCESSOR, "/debug/pipeline-health")[1]
    if pipeline.get("backend") != "redis":
        raise RuntimeError("Expected the event processor to use Redis")
    print("Redis Streams: connected")

    trace = "portfolio-" + uuid4().hex[:8]
    wait_for(
        lambda: request(API, "/items/user:123", trace=trace)[0] == 200,
        15,
        "the item request through the application services",
    )

    def trace_path():
        query = urlencode({"trace_id": trace})
        _, body = request(API, "/trace/view?" + query)
        path = body.get("path", [])
        expected = ["api-service", "auth-service", "cache-service"]
        return path if path[:3] == expected else None

    print("Trace: " + " -> ".join(wait_for(trace_path, 5, "the request trace")))
    status, _ = request(API, "/purchase")
    if status != 200:
        raise RuntimeError(f"Baseline purchase returned HTTP {status}")
    print("Baseline purchase: HTTP 200")
    status, _ = request(PAYMENT, "/faults/payment-error", body={"enabled": True})
    if status != 200:
        raise RuntimeError("Could not enable the local payment fault")
    try:
        def verify_incident():
            for i in range(4):
                status, _ = request(API, "/purchase", trace=f"{trace}-fault-{i}")
                if status != 502:
                    raise RuntimeError(f"Faulted purchase returned HTTP {status}, expected 502")
            _, body = request(RCA, "/rca/latest")
            if "payment-service" in body.get("primary_root_cause", []):
                return body
            return None

        incident = wait_for(verify_incident, 12, "payment root-cause candidate")
        print("Faulted purchase: HTTP 502")
        print(f"Top RCA candidate: payment-service ({incident['status']})")
    finally:
        status, _ = request(PAYMENT, "/faults/payment-error", body={"enabled": False})
        if status != 200:
            raise RuntimeError("Could not reset the local payment fault")
    status, _ = request(PAYMENT, "/faults/reset", body={})
    if status != 200:
        raise RuntimeError("Could not reset common payment faults")
    wait_for(lambda: request(API, "/purchase")[0] == 200, 8, "a successful purchase after reset")
    print("Recovery: HTTP 200 after fault reset")
    print("PASS: trace, incident candidate, and recovery verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--running", action="store_true", help="Use an existing local stack with synthetic traffic off")
    args = parser.parse_args()
    if not args.running:
        subprocess.run(
            ["docker", "compose", "up", "--build", "-d", "--wait", "--wait-timeout", "120"],
            cwd=REPO,
            env={**os.environ, "SYNTHETIC_GENERATOR_ENABLED": "false", "AUTO_CHAOS_ENABLED": "false"},
            check=True,
        )
    verify()


if __name__ == "__main__":
    main()
