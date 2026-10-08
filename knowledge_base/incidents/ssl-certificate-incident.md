# Incident Report: Nova API Certificate Rotation Failure

Incident ID: INC-2026-003
Date: 2026-09-28
Service: Nova Integration Gateway
Severity: SEV-1
Status: Resolved

## Summary

On 2026-09-28, the Nova Integration Gateway began failing outbound HTTPS
requests after the certificate used by the internal Partner API was rotated.

Both Python Requests clients and JavaScript Axios clients were affected.

The gateway reported SSL certificate verification failures because the new
intermediate certificate was not included in the configured CA bundle.

## Symptoms

Developers observed:

- Large increase in HTTPS request failures
- `SSLError` exceptions from Python services
- SSL-related Axios errors from JavaScript services
- Partner API requests failing immediately
- No application-level HTTP response being received
- Increased retry activity

The failures started immediately after the Partner API certificate rotation.

## Timeline

### 06:40 IST

The Partner API certificate was rotated as part of scheduled maintenance.

### 06:47 IST

The Nova Integration Gateway began reporting HTTPS connection failures.

### 06:55 IST

Monitoring detected a sharp increase in outbound request failures.

### 07:05 IST

The engineering team confirmed that the Partner API was reachable but TLS
certificate verification was failing.

### 07:18 IST

The team compared the certificate chain presented by the Partner API with
the CA bundle configured in the gateway.

### 07:30 IST

The new intermediate CA certificate was found to be missing from the
gateway's custom CA bundle.

### 07:45 IST

The CA bundle was updated and deployed to the Python services.

### 08:05 IST

The JavaScript services were restarted with the updated certificate
configuration.

### 08:20 IST

HTTPS requests returned to normal.

## Root Cause

The Partner API certificate rotation introduced a new intermediate
certificate.

The Nova Integration Gateway used a custom CA bundle that did not contain
the new intermediate certificate.

As a result, clients could not construct a trusted certificate chain.

Certificate verification therefore failed before an HTTP response could be
received.

## Python Client

Several Python services use Requests for outbound HTTPS requests.

The services configure certificate verification using a custom CA bundle.

The relevant configuration uses the environment variable:

    REQUESTS_CA_BUNDLE

The Python services reported errors similar to:

    requests.exceptions.SSLError

with an underlying certificate verification failure.

## JavaScript Client

The JavaScript services use Axios for outbound HTTPS requests.

The Axios clients also performed HTTPS certificate verification through the
underlying network adapter and Node.js TLS configuration.

The Axios requests failed before receiving an HTTP response.

## Why This Was Difficult to Diagnose

The application logs initially suggested that the Partner API was
unavailable.

However, the API was reachable at the network level.

The failure occurred during TLS certificate verification before the HTTP
request could complete.

This meant that:

- No normal HTTP status code was returned.
- Application-level response handlers were not triggered.
- Retry logic increased the number of failed connection attempts.
- The problem affected multiple client implementations.

## Resolution

The engineering team:

1. Obtained the new intermediate CA certificate.
2. Added it to the gateway's custom CA bundle.
3. Deployed the updated bundle to Python services.
4. Restarted affected JavaScript services.
5. Verified successful TLS negotiation.
6. Confirmed successful Partner API requests.

## Preventive Actions

- Add certificate-chain validation to deployment checks.
- Monitor certificate expiration and rotation events.
- Test custom CA bundles before certificate rotations.
- Alert on sudden increases in SSL/TLS verification failures.
- Document certificate configuration for all HTTP clients.
- Avoid disabling certificate verification as a workaround.

## Key Technical Concepts

- TLS certificate verification
- CA bundles
- intermediate certificates
- certificate chains
- `REQUESTS_CA_BUNDLE`
- `requests.exceptions.SSLError`
- Axios HTTPS requests
- Node.js TLS configuration
- HTTP adapters
- connection failures
- HTTP response vs TLS failure

## Related Corpus Documents

### Requests

- `issues/requests/requests-issue-6235.md`
- `issues/requests/requests-issue-6254.md`
- `issues/requests/requests-issue-3908.md`
- `requests_corpus/code/adapters.py`
- `requests_corpus/code/utils.py`

### Axios

- `issues/axios/axios-issue-5563.md`
- `axios_corpus/code/resolveConfig.js`
- `axios_corpus/code/dispatchRequest.js`

## Incident-Specific Facts

The following details are specific to this incident and are not part of the
public Requests or Axios documentation:

- Incident ID: `INC-2026-003`
- Service: `Nova Integration Gateway`
- Date: `2026-09-28`
- Partner API certificate rotation at `06:40 IST`
- Missing intermediate certificate in the custom CA bundle
- Recovery completed at `08:20 IST`

These details should only be returned when the incident document is
retrieved from the knowledge base.