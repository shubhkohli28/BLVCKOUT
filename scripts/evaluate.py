"""Run controlled trials against the isolated local Compose stack."""
import argparse
import json
import random
import statistics
import time
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from demo import API, RCA, request

METHODS = ("errors", "latency", "original", "trace_aware")
PORTS = {"payment": 8008, "auth": 8007, "cache": 8001, "database": 8002, "notification": 8009}


@dataclass(frozen=True)
class Scenario:
    controls: tuple
    requests: tuple


PAY = ("payment", "payment-error", True)
CACHE = ("cache", "cache-error", True)
DB = ("database", "database-error", True)
READ = "/items/user:123"
SCENARIOS = {
    "healthy": Scenario((), ((READ, 200), ("/purchase", 200))),
    "payment_failure": Scenario((PAY,), (("/purchase", 502),) * 2),
    "auth_latency": Scenario((("auth", "latency", 620),), (("/login", 200),)),
    "cache_outage": Scenario((CACHE,), ((READ, 502),) * 2),
    "pool_exhaustion": Scenario((("database", "pool-exhaustion", True),), (("/purchase", 502),) * 2),
    "notification_delay": Scenario((("notification", "notification-delay", 650),), (("/notify", 200),)),
    "downstream_timeout": Scenario((("notification", "notification-delay", 3250),), (("/notify", 502),)),
    "cascade": Scenario((DB,), ((READ, 502), ("/purchase", 502))),
    "simultaneous": Scenario((PAY, CACHE), (("/purchase", 502), (READ, 502)) * 2),
}


def control(service, route, value):
    field = "enabled" if type(value) is bool else "extra_latency_ms"
    base = f"http://127.0.0.1:{PORTS[service]}"
    code, _ = request(base, "/faults/" + route, body={field: value})
    if code != 200:
        raise RuntimeError(f"{route} returned {code}")


def snapshot(ids):
    query = "&".join("trace_id=" + tid for tid in ids)
    status, data = request(RCA, "/rca/compare?" + query)
    if status != 200 or data["remediation"]:
        raise RuntimeError("Start the evaluation stack with REMEDIATION_ENABLED=false")
    return data


def trial(name):
    scenario = SCENARIOS[name]
    expected = {service + "-service" for service, _, _ in scenario.controls}
    ids = [uuid4().hex for _ in scenario.requests]
    if request("http://127.0.0.1:8001", "/cache/clear", body={})[0] != 200:
        raise RuntimeError("Cannot ensure a cold read")
    with ExitStack() as cleanup:
        for service, fault, value in scenario.controls:
            cleanup.callback(control, service, fault, type(value)())
            control(service, fault, value)
        def send_requests():
            for tid, (route, status) in zip(ids, scenario.requests):
                actual, _ = request(API, route, trace=tid)
                if actual != status:
                    raise RuntimeError(f"{name} {route}: expected {status}, received {actual}")

        pool = cleanup.enter_context(ThreadPoolExecutor(max_workers=1))
        start = time.monotonic()
        traffic = pool.submit(send_requests)
        end = start + 7
        first_seen = {}
        completed_at = None
        while time.monotonic() < end:
            if traffic.done():
                traffic.result()
            data = snapshot(ids)
            now = time.monotonic()
            for method, candidates in data["rankings"].items():
                if candidates and candidates[0] in expected:
                    first_seen.setdefault(method, round((now - start) * 1000, 1))
            if traffic.done() and set(data["completed"]) == set(ids):
                completed_at = completed_at or now
                if now - completed_at >= 0.45:
                    break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"Missing or incomplete telemetry for {name}")
    for route in {route for route, _ in scenario.requests}:
        if request(API, route)[0] != 200:
            raise RuntimeError(f"{name}: recovery failed for {route}")
    return {"scenario": name, "roots": sorted(expected), "rankings": data["rankings"],
            "first_correct_ms": first_seen, "events": data["events"]}


def summary(rows):
    incidents = [r for r in rows if r["roots"]]
    controls = [r for r in rows if not r["roots"]]
    result = {}
    for method in METHODS:
        delays = [r["first_correct_ms"][method] for r in incidents if method in r["first_correct_ms"]]
        ranks = [(r["rankings"][method], set(r["roots"])) for r in incidents]
        result[method] = {
            "incidents": len(incidents),
            "top1": sum(bool(roots.intersection(rank[:1])) for rank, roots in ranks),
            "top3": sum(bool(roots.intersection(rank[:3])) for rank, roots in ranks),
            "all_roots_top3": sum(roots.issubset(rank[:3]) for rank, roots in ranks),
            "no_diagnosis": sum(not rank for rank, _ in ranks),
            "healthy_trials": len(controls),
            "false_alarms": sum(bool(r["rankings"][method]) for r in controls),
            "first_correct_samples": len(delays),
            "mean_first_correct_ms": round(statistics.mean(delays), 1) if delays else None,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 100:
        parser.error("Use 1..100 rounds")
    snapshot(["preflight"])
    rng = random.Random(args.seed)
    rows = []
    for _ in range(args.rounds):
        names = list(SCENARIOS)
        rng.shuffle(names)
        for name in names:
            row = trial(name)
            print(name, row["rankings"], flush=True)
            rows.append(row)
    report = {"seed": args.seed, "rounds": args.rounds, "summary": summary(rows), "trials": rows}
    print(json.dumps(report["summary"], indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
