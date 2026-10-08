# Issue: SSLContext verify_mode is ignored by Requests

Repository: psf/requests
Issue: #6254
URL: https://github.com/psf/requests/issues/6254
Category: SSL / HTTPAdapter / SSLContext
Status: Closed

## Body

### Problem

A custom Python `ssl.SSLContext` is created with:

    verify_mode = ssl.CERT_NONE

The context is then passed to Requests through a custom `HTTPAdapter`.

The reporter expected certificate verification to be disabled because the SSL context uses `ssl.CERT_NONE`.

However, Requests still raises an SSL certificate verification error.

### Expected Result

The request should not perform SSL certificate verification when the supplied SSL context has:

    context.verify_mode = ssl.CERT_NONE

### Actual Result

Requests raises:

    SSLError(SSLCertVerificationError(
        1,
        '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: '
        'unable to get local issuer certificate'
    ))

The reporter concluded that the `verify_mode` configured on the custom SSL context was being ignored by Requests.

## Reproduction

The issue uses a custom `SSLContextAdapter` derived from:

    requests.adapters.HTTPAdapter

The adapter passes the custom SSL context to the pool manager using:

    kwargs['ssl_context'] = self.ssl_context

A `requests.Session()` is then created and the adapter is mounted on the HTTPS scheme.

The custom context is created using a function similar to:

    def create_ssl_context(
        verify_mode=ssl.CERT_NONE,
        key_file=None,
        cert_file=None,
        cafile=None,
        tls_min_version=None
    ):
        context = ssl.SSLContext(ssl.PROTOCOL_SSLv23)
        context.verify_mode = verify_mode
        return context

The session then uses the custom adapter to perform an HTTPS POST request.

## Important Technical Details

The issue involves the interaction between:

- `requests.Session`
- `HTTPAdapter`
- custom `ssl.SSLContext`
- `SSLContext.verify_mode`
- `ssl.CERT_NONE`
- the Requests `verify` parameter
- SSL certificate verification
- urllib3 connection configuration

The important distinction is that configuring `verify_mode` on the SSL context does not by itself override the certificate-verification behavior controlled by Requests.

## Key Comment / Investigation

A later comment identified that the request's `verify` argument was being passed as `True` even though the adapter's SSL context had `verify_mode` set to `ssl.CERT_NONE`.

The proposed solution in that comment was to explicitly set the Requests `verify` parameter to `False` when certificate verification is intended to be disabled.

A later Requests maintainer explained that this behavior is intentional: custom adapters should not silently opt Requests out of certificate verification. The caller must explicitly use:

    verify=False

or handle certificate verification through the adapter's certificate-verification logic.

## Key Technical Concepts

- `ssl.SSLContext`
- `SSLContext.verify_mode`
- `ssl.CERT_NONE`
- `requests.Session`
- `HTTPAdapter`
- custom adapters
- `verify=True`
- `verify=False`
- SSL certificate verification
- HTTPS
- urllib3

## Resolution / Status

The GitHub issue is closed.

The discussion clarifies that an adapter's SSL context should not silently disable Requests' certificate verification. Explicit configuration through Requests, such as `verify=False`, is required when certificate verification is intentionally disabled.

## Relevance to Requests Code

This issue is closely related to the Requests `HTTPAdapter` implementation, particularly the handling of:

- SSL contexts
- the `verify` parameter
- connection pool configuration
- certificate verification