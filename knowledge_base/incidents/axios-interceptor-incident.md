# The Larkspur checkout classification exercise

This is fictional, synthetic benchmark material. It does not describe an actual organization or production incident.

## Scenario
A demo checkout calls the fictional Larkspur quote service using one Axios instance. The client has a response interceptor that receives rejected requests before a caller sees the failure.

## Trigger
The quote service was configured to pause selected responses beyond the test client's deadline. Separately, the exercise injected an expired session, a failed network connection, and an explicit user cancellation.

## Symptom
Some failed checkout requests showed a sign-in notice even though the session was valid. The notice also appeared when a user backed out of checkout.

## Diagnosis
The rejected-response interceptor routed every error without a successful response through the authentication handler. A timeout has no HTTP 401 response, so treating the absence of a response as an authentication failure hid the actual outcome.

## HTTP response errors
The authentication flow now requires an actual HTTP response with status 401. Other non-success statuses keep their HTTP classification and are returned to the caller.

## Timeouts
The interceptor recognizes the configured Axios timeout error separately. The exercise asserts that a slow response never opens the sign-in workflow.

## Network failures
A request that received no HTTP response was classified as a network failure only after checking for timeout and cancellation. With no response object, there is no HTTP status to interpret.

## Cancellation
An explicit abort is classified as cancellation, exits quietly, and never triggers retries or the authentication flow.

## Regression check
The exercise runs four independent injections and verifies the outcome for each. It records which branch the interceptor took to distinguish client classification from a server-side authentication decision.
