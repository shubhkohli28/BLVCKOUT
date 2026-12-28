"""Rank observable symptoms without using fault controls or expected labels."""
from collections import Counter, defaultdict

DEPENDENCIES = {
    "api-service": ["auth-service", "cache-service", "payment-service", "notification-service"],
    "auth-service": ["cache-service"],
    "cache-service": ["database-service"],
    "database-service": [],
    "payment-service": ["database-service"],
    "notification-service": [],
}


def descendants(service):
    found = set()
    pending = list(DEPENDENCIES.get(service, []))
    while pending:
        child = pending.pop()
        if child not in found:
            found.add(child)
            pending.extend(DEPENDENCIES.get(child, []))
    return found


def symptoms(events, threshold):
    """Use request outcomes, never rolling averages inherited from earlier requests."""
    traces = defaultdict(set)
    errors = Counter()
    peaks = {}
    for event in events:
        service = event["service"]
        latency = float(event.get("latency") or 0)
        if event.get("event_type") == "ERROR":
            errors[service] += 1
        elif event.get("event_type") != "RESPONSE_SENT":
            continue
        if latency > threshold:
            peaks[service] = max(peaks.get(service, 0), latency)
        if latency > threshold or event.get("event_type") == "ERROR":
            trace = event.get("otel_trace_id") or event.get("trace_id")
            if trace and trace != "system":
                traces[trace].add(service)
    return traces, errors, peaks


def trace_rank(hypotheses, events, threshold):
    """Prefer the deepest symptomatic dependency on each individual request."""
    traces, errors, peaks = symptoms(events, threshold)
    # A completed, fast request should not inherit the previous request's
    # rolling error rate. Retain pure metric alerts with no HTTP outcome.
    completed = {e["service"] for e in events if e.get("event_type") == "RESPONSE_SENT"}
    hypotheses = [h for h in hypotheses
                  if h.service not in completed or h.service in errors or h.service in peaks]
    if not traces:
        return sorted(hypotheses, key=lambda h: -h.score)
    direct = Counter()
    propagated = Counter()
    for services in traces.values():
        for service in services:
            if descendants(service) & services:
                propagated[service] += 1
            else:
                direct[service] += 1

    def rank(candidate):
        name = candidate.service
        count = direct[name] + propagated[name]
        fraction = direct[name] / count if count else 0
        return (0.55 * fraction + 0.45 * candidate.score, direct[name], candidate.score)

    return sorted(hypotheses, key=rank, reverse=True)


def compare(hypotheses, events, threshold):
    _, errors, peaks = symptoms(events, threshold)
    return {
        "errors": sorted(errors, key=lambda name: (-errors[name], name)),
        "latency": sorted(peaks, key=lambda name: (-peaks[name], name)),
        "original": [h.service for h in sorted(hypotheses, key=lambda h: -h.score)],
        "trace_aware": [h.service for h in trace_rank(hypotheses, events, threshold)],
    }
