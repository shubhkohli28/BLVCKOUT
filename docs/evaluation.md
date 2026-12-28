# Fault localization experiment

A slow API response often includes time spent waiting for another service. The experiment asks whether the ranker can distinguish the dependency that failed from the services that surfaced its symptoms.

## Reproduce

Run these commands from the repository root on an isolated local stack with Python 3.11+ and Docker Compose. No cloud credentials are required. This clears the lab cache and temporarily changes local fault settings. Use synthetic requests only.

```bash
export REMEDIATION_ENABLED=false
python scripts/demo.py
python scripts/verify_tracing.py
python scripts/evaluate.py --rounds 5 --seed 42 --output trials-local.json
docker compose down
unset REMEDIATION_ENABLED
```

In PowerShell set `$env:REMEDIATION_ENABLED = "false"` first and remove it with `Remove-Item Env:REMEDIATION_ENABLED` afterward. The demo disables synthetic traffic and automatic chaos for the stack. The evaluator checks that remediation triggers are disabled so background resets cannot change the experiment. After each trial it disables the injected faults and verifies a successful response from every tested route. Stop and recreate the lab after a forced interruption.

## What was measured

The [saved run](trials.json) used ten local FastAPI processes on Linux with Python 3.12, Redis 6.2.14, OpenTelemetry SDK 1.36.0, Jaeger 2.23.0 and a 1.5-second propagation threshold. Each round shuffles nine scenarios with the same seeded random generator. The run used five rounds. Each scenario makes real HTTP requests to the local services. The payment, notification and inventory data stores are simulations.

| Scenario | Stimulus | Expected HTTP response |
| --- | --- | --- |
| Healthy | Cold read and purchase | 200 |
| Payment error | Two failed purchases | 502 |
| Authentication latency | Add 620 ms before validation | 200 |
| Cache outage | Fail two cold reads | 502 |
| Pool exhaustion | Reserve all four simulated database slots | 502 |
| Notification delay | Add 650 ms | 200 |
| Downstream timeout | Delay notification 3,250 ms beyond the API's three-second timeout | 502 |
| Database cascade | Fail one cold read and one purchase through different call paths | 502 |
| Simultaneous failures | Payment and cache faults active together across four alternating calls | 502 |

## Ranking methods

The read-only `GET /rca/compare` endpoint accepts up to 16 repeated `trace_id` parameters. It selects only those requests from the RCA window. It receives no expected service names or fault settings. Each method sees the same normalized events. The comparison uses the worst observed status per service in those requests. The live dashboard instead combines concurrent requests and rolling service health.

- **Error count** orders services by the number of ERROR events.
- **Peak latency** orders services by maximum request latency exceeding 500 ms. Both simple baselines resolve ties by service name.
- **Prior score** uses the existing temporal, dependency and signal-strength score with its penalties and bonuses. Both scored methods use the corrected auth-to-cache dependency and the same candidate generator. This isolates the ranking change from topology changes.
- **Trace-aware ranking** groups symptoms by OpenTelemetry trace ID, falling back to the application ID. For each service it counts the fraction of symptomatic traces with no symptomatic dependency below that service. It weights this fraction at 55% and the prior confidence at 45%. It filters candidates backed only by stale rolling metrics when current HTTP outcomes are healthy. The original confidence remains separate from ranking priority.

## Results

| Method | Top 1 | Top 3 | All roots in top 3 | No diagnosis | False alarms | Mean time to first correct leader |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Error count | 15/40 | 25/40 | 25/40 | 10/40 | 0/5 | 287 ms over 15 |
| Peak latency | 5/40 | 15/40 | 15/40 | 25/40 | 0/5 | 3,494 ms over 5 |
| Prior score | 7/40 | 40/40 | 40/40 | 0/40 | 2/5 | 381 ms over 7 |
| Trace-aware | 40/40 | 40/40 | 40/40 | 0/40 | 0/5 | 841 ms over 40 |

Top 1 and top 3 require at least one injected root in the final first one or three positions. The all-roots column requires both causes in simultaneous trials. A healthy trial counts as a false alarm if the final candidate list is nonempty. An empty list on a fault is a miss.

Timing starts immediately before the first affected request. The evaluator polls approximately every 50 ms and records the first correct top-ranked candidate, including time spent in the affected service, Redis processing and polling. Means exclude misses and therefore span different scenario mixes. Final ranks are sampled after API completion plus a 450 ms settling period. An incomplete window fails the experiment.

The controlled trials reuse eight fault patterns from development, on one dependency graph. The service processes retain rolling history between trials. The benchmark supplies request IDs and does not evaluate general incident discovery, production accuracy or automatic remediation. A slow caller and a slow dependency on the same trace can still be independent failures. The method may incorrectly prefer the dependency, especially with missing spans or unrelated branches.
