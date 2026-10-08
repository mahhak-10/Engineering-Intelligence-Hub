# Issue: SSL error with Requests 2.28.x

Repository: psf/requests
Issue: #6235
URL: https://github.com/psf/requests/issues/6235
Category: SSL / Certificate Verification
Status: Closed

## Body

### Problem

An HTTP POST request fails with an SSL certificate verification error when using Requests 2.28.1 with SSL verification enabled.

The same request works successfully after downgrading Requests to version 2.27.1.

The reported environment has the client SSL certificate installed in the Windows certificate store.

The issue asks whether Requests 2.28.x changed the way SSL certificates are obtained from the Windows certificate store.

### Expected Result

The report transfer should succeed with SSL verification enabled.

### Actual Result

The request fails with:

SSLError(SSLCertVerificationError(1,
'[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
unable to get local issuer certificate (_ssl.c:1091)'))

### Version Comparison

Working version:

Requests 2.27.1

Failing version:

Requests 2.28.1

The reporter observed the behavior while performing an HTTP POST transfer.

## System Information

- Python: 3.9.10
- Requests: 2.28.1
- urllib3: 1.26.12
- charset-normalizer: 2.0.12
- idna: 3.3
- CPython
- Platform: Windows
- System SSL: 1.0.2df
- pyOpenSSL: not used
- cryptography: not installed

## Error

The important error reported was:

SSL: CERTIFICATE_VERIFY_FAILED:
unable to get local issuer certificate

The exception was wrapped as:

requests.exceptions.SSLError

## Key Technical Concepts

- SSL/TLS certificate verification
- `SSLError`
- `SSLCertVerificationError`
- `CERTIFICATE_VERIFY_FAILED`
- Windows certificate store
- Requests 2.28.1
- Requests 2.27.1
- SSL verification enabled

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example involving a Requests version change and SSL certificate verification behavior.

## Related Requests Concepts

Requests verifies SSL certificates for HTTPS requests by default. The `verify` parameter controls certificate verification, and a CA bundle can be supplied when needed. Requests documentation also describes `REQUESTS_CA_BUNDLE` as an environment variable for specifying a CA bundle. 