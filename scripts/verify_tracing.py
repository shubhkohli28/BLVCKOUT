"""Check W3C propagation, parentage and correlation in the real Jaeger store."""
import json
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

from demo import API, OPENER, PROCESSOR, request, wait_for

JAEGER = "http://127.0.0.1:16686"
PATH = ["api-service", "auth-service", "cache-service", "database-service"]
EDGES = set(zip(PATH, PATH[1:]))


def main():
    tid = uuid4().hex
    legacy = "journey-" + tid[:10]
    assert request("http://127.0.0.1:8001", "/cache/clear", body={})[0] == 200
    headers = {"traceparent": f"00-{tid}-0123456789abcdef-01", "X-Trace-ID": legacy}
    with OPENER.open(Request(API + "/items/user:123", headers=headers), timeout=8) as response:
        assert response.headers["X-Trace-ID"] == legacy
        assert response.headers["X-OTel-Trace-ID"] == tid

    def correlated():
        events = request(PROCESSOR, "/normalized-events?seconds=3")[1]["events"]
        rows = [e for e in events if e.get("trace_id") == legacy and e.get("otel_trace_id") == tid]
        return all({e["service"] for e in rows if e["source_topic"] == topic and e.get("span_id")}
                   >= set(PATH) for topic in ("logs_topic", "metrics_topic"))

    wait_for(correlated, 3, "correlated logs and metrics")
    assert request(API, "/trace/view?trace_id=" + legacy)[1]["otel_trace_id"] == tid

    def traced():
        try:
            with OPENER.open(JAEGER + "/api/traces/" + tid, timeout=5) as response:
                traces = json.load(response).get("data")
        except HTTPError as error:
            if error.code == 404:
                return False
            raise
        if not traces:
            return False
        trace = traces[0]
        names = {s["spanID"]: trace["processes"][s["processID"]]["serviceName"] for s in trace["spans"]}
        edges = {(names.get(ref["spanID"]), names[s["spanID"]]) for s in trace["spans"]
                 for ref in s.get("references", []) if ref["refType"] == "CHILD_OF"}
        return EDGES <= edges

    wait_for(traced, 20, "Jaeger parent-child spans")

    def mapped():
        edges = request(API, "/dependencies")[1].get("edges", [])
        return EDGES <= {(e["parent"], e["child"]) for e in edges if e["callCount"] > 0}

    wait_for(mapped, 20, "observed dependencies")
    print("PASS: one W3C trace, four services, three Jaeger edges, correlated logs and metrics")


if __name__ == "__main__":
    main()
