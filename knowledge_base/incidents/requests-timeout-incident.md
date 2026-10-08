# Incident Report: Atlas API Requests Timing Out

Incident ID: INC-2026-001
Date: 2026-09-14
Service: Atlas API Gateway
Severity: SEV-2
Status: Resolved

## Summary

On 2026-09-14, the Atlas API Gateway experienced intermittent request
timeouts when communicating with the internal Orders service.

Approximately 18% of requests to the Orders service exceeded the configured
client timeout during the incident window.

## Symptoms

Developers observed:

- Increased `ReadTimeout` and `ConnectionError` exceptions
- Increased API latency
- Requests to the Orders service taking longer than expected
- Retry activity increasing on the gateway

The problem was most visible for requests using a shared
`requests.Session()`.

## Timeline

### 10:05 IST

Monitoring detected an increase in failed requests from the Atlas API
Gateway.

### 10:12 IST

The engineering team identified that the majority of failures involved
requests to the Orders service.

### 10:20 IST

Investigation showed that several requests were using a shared
`requests.Session()` with connection reuse.

### 10:31 IST

The team reviewed the request timeout configuration and identified that the
client used:

    timeout=(5, 30)

The first value represented the connection timeout and the second represented
the read timeout.

### 10:45 IST

The team compared the failing behavior with the Requests session and
streaming-response behavior documented in the internal knowledge base.

### 11:05 IST

The Orders service connection pool configuration was adjusted and the
affected gateway instances were restarted.

### 11:20 IST

Error rates returned to normal.

## Root Cause

The incident was caused by slow responses from the Orders service combined
with connection reuse through a shared Requests session.

The configured read timeout was reached while the gateway was waiting for
response data.

The behavior was amplified by retries, which increased the number of
requests being sent to the already overloaded Orders service.

## Technical Details

The gateway uses:

    requests.Session()

for outbound HTTP communication.

The request configuration was:

    timeout=(5, 30)

The gateway also uses an `HTTPAdapter` with connection pooling.

The incident was particularly visible on endpoints returning large or
slowly streamed responses.

## Resolution

The team:

1. Adjusted the Orders service connection pool configuration.
2. Restarted affected gateway instances.
3. Reduced unnecessary retries.
4. Added monitoring for read-timeout rates.
5. Added a dashboard tracking outbound Requests latency.

## Preventive Actions

- Review timeout values for all outbound services.
- Monitor connection-pool utilization.
- Avoid excessive retries during downstream degradation.
- Add alerts for increases in `ReadTimeout`.
- Document the relationship between Sessions, connection reuse, and
  timeouts.

## Related Source Concepts

This incident is related to:

- `requests.Session`
- `HTTPAdapter`
- request timeouts
- `ReadTimeout`
- `ConnectionError`
- response streaming
- connection pooling
- retries

## Related Corpus Documents

- `issues/requests/requests-issue-4894.md`
- `issues/requests/requests-issue-5430.md`
- `issues/requests/requests-issue-6254.md`
- `requests_corpus/code/sessions.py`
- `requests_corpus/code/adapters.py`