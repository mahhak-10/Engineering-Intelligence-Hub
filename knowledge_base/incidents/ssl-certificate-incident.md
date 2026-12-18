# The Juniper Relay certificate-chain exercise

This is fictional, synthetic benchmark material. It does not describe an actual organization or production incident.

## Scenario
A fictional partner gateway called Juniper Relay serves the same HTTPS test endpoint to a Node Axios client and a Python Requests client.

## Change
The exercise rotated the server leaf certificate to one signed by a different test intermediate. The gateway then served the leaf without its issuing intermediate.

## Symptom
Both clients rejected TLS handshakes after the rotation. Calls that used a cached or preconfigured issuing intermediate could mask the incomplete server chain.

## Requests evidence
Python raised a certificate verification error surfaced as Requests SSLError. The call did not produce an HTTP response. The environment used a test trust bundle configured through REQUESTS_CA_BUNDLE.

## Axios evidence
Axios on Node surfaced a TLS verification failure with no response object. Its test process used an approved Node trust configuration for the test root. The response interceptor kept this separate from HTTP 401.

## Certificate chain
The server should send the leaf and the required intermediate certificates. Trusting the correct root on the client does not replace the missing intermediate sent by the server.

## CA bundle configuration
The test root was present in the Requests and Node trust configurations. The operators verified the intended bundles before diagnosing the chain. Each client used its supported trust configuration.

## Root cause
The new certificate's issuing intermediate was missing from the gateway's configured chain. The failure occurred before HTTP request handling.

## Remediation
The exercise operators configured the gateway to serve the leaf and its correct intermediate, then reloaded the gateway. Clients kept certificate verification and hostname checking enabled.

## HTTP distinction
An HTTP error has a received response and a status code. A TLS handshake failure reaches the caller without an HTTP status and must not be translated into an authentication failure.

## Cross-library validation
After the simulated gateway reload, both clients completed verified handshakes with clean trust state and received HTTP responses. A deliberate HTTP 401 remained a separate test case.

## Follow-up
The exercise checks the served certificate chain and expiry after each test rotation and runs both clients against the endpoint before accepting the change.
