from prometheus_client import Counter, Gauge, Histogram

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "path", "status"],
)

llm_requests_total = Counter(
    "llm_requests_total",
    "Total LLM and embedding requests",
    ["provider", "operation", "outcome"],
)

outbox_pending_events = Gauge(
    "outbox_pending_events",
    "Number of unpublished events in outbox_events",
)

events_processed_total = Counter(
    "events_processed_total",
    "Total domain events processed by worker",
    ["event_type", "outcome"],
)

events_consumer_lag = Gauge(
    "events_consumer_lag",
    "Pending messages in Redis Streams consumer group",
    ["consumer_group"],
)
