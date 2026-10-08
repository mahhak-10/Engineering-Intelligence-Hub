# Incident Report: Orion Checkout Requests Returning Incorrect Errors

Incident ID: INC-2026-002
Date: 2026-09-21
Service: Orion Checkout Service
Severity: SEV-2
Status: Resolved

## Summary

On 2026-09-21, the Orion Checkout Service began reporting incorrect error
messages for failed payment API requests.

Requests that exceeded the configured Axios timeout were being processed by
the response interceptor as generic authentication failures.

This caused the monitoring system to report an increase in HTTP 401 errors
even though the downstream payment service was experiencing latency.

## Symptoms

Developers observed:

- Increased HTTP 401 error metrics
- Increased Axios timeout failures
- Checkout requests taking longer than expected
- Incorrect authentication alerts
- Customers receiving a generic "session expired" message

The problem only affected requests passing through the shared Axios client.

## Timeline

### 14:10 IST

Monitoring detected an increase in checkout failures.

### 14:17 IST

The team noticed that the majority of failures were being reported as
authentication errors.

### 14:25 IST

Investigation showed that the downstream Payment API was responding slowly.

### 14:32 IST

Engineers identified that the Checkout Service used a shared Axios instance
with a response interceptor.

### 14:40 IST

The interceptor logic was found to handle all rejected requests using the
same authentication-error path.

### 14:52 IST

The team identified that timeout errors were not being distinguished from
HTTP 401 responses.

### 15:15 IST

The interceptor was modified to check the Axios error code before handling
authentication failures.

### 15:30 IST

Checkout failures returned to normal levels.

## Root Cause

The root cause was incorrect error classification in the Axios response
interceptor.

The interceptor treated every rejected request as an authentication
failure.

However, Axios timeout failures are represented as errors and do not
necessarily contain an HTTP 401 response.

As a result, timeout failures entered the authentication handling branch.

## Technical Details

The Checkout Service creates a shared Axios instance:

    const client = axios.create({
        timeout: 8000
    });

The instance uses a response interceptor:

    client.interceptors.response.use(
        response => response,
        error => {
            if (error.response && error.response.status === 401) {
                handleAuthenticationFailure();
            }

            return Promise.reject(error);
        }
    );

The problem occurred when the downstream Payment API took longer than
8 seconds to respond.

The resulting Axios error did not represent an HTTP 401 response, but the
application's error-handling logic incorrectly classified the failure.

## Resolution

The interceptor was updated to explicitly distinguish:

1. HTTP response errors
2. Timeout errors
3. Network errors
4. Cancellation errors

Timeout errors are now handled separately from authentication failures.

The application also records the Axios error code in structured logs.

## Preventive Actions

- Add separate handling for Axios timeout errors.
- Do not classify all rejected requests as authentication failures.
- Log `error.code` and `error.response?.status` separately.
- Add tests for timeout, cancellation, network, and HTTP errors.
- Monitor downstream latency independently from authentication failures.

## Related Source Concepts

This incident is related to:

- Axios instances
- response interceptors
- `timeout`
- Axios errors
- `error.code`
- `error.response`
- HTTP status codes
- request cancellation
- network errors

## Related Corpus Documents

- `issues/axios/axios-issue-1174.md`
- `issues/axios/axios-issue-5533.md`
- `issues/axios/axios-issue-370.md`
- `axios_corpus/code/InterceptorManager.js`
- `axios_corpus/code/AxiosError.js`
- `axios_corpus/code/dispatchRequest.js`