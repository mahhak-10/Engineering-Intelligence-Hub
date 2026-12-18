# The Paper Kite gateway timeout exercise

This is fictional, synthetic benchmark material. It does not describe an actual organization or production incident.

## Scenario
A Requests-based gateway fetches a mock order stream from the fictional Paper Kite service. Its worker uses a persistent Session so HTTP connections can be reused across requests.

## Trigger
The exercise delayed bytes after the mock service accepted connections. Under load, several workers also stopped consuming streamed responses before the end of the body.

## Timeout evidence
The gateway used a timeout tuple of 2 seconds to connect and 9 seconds to read. Connections normally opened quickly. The read timeout fired when the service stopped delivering bytes, even though the connection had already been established. The read timeout is not a total request deadline.

## Session reuse
The shared Session reused connections through its adapter's pool. Streaming responses withheld a connection from reuse while the response body remained unread and unclosed.

## Why later requests slowed
Unreleased responses reduced the number of usable connections across the gateway's requests. At the same time, retries added traffic to the already slow mock order service and increased contention. A retry could not free a response held by an earlier request.

## Streaming correction
The exercise updated callers to consume streams fully or close the Response promptly using its context manager, including on early exits and exceptions.

## Pool and retry changes
The gateway aligned worker concurrency with its connection-pool capacity. It capped retries on idempotent requests, added backoff, and stopped retrying cancellations and deliberate early stream exits.

## Verification
A new load run confirmed that partially consumed streams were closed and later requests could reuse pool capacity. The gateway tracked connect and read timeouts separately, alongside pool wait and retry counts.

## Lessons
Investigate upstream read latency, response lifecycle and retry amplification together. Session reuse alone is useful and does not establish the cause of a timeout.
