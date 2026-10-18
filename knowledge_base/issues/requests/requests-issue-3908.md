# Issue: REQUESTS_CA_BUNDLE does not fall back on system cert chain in Python 3.6

Repository: psf/requests
Issue: #3908
URL: https://github.com/psf/requests/issues/3908
Category: SSL / CA Bundle / Environment Variables
Status: Closed

## Body

### Problem

The reporter encountered SSL validation errors when using the
`REQUESTS_CA_BUNDLE` environment variable with Python 3.6.

The application needed to communicate with both:

- a local HTTPS server using a self-signed certificate
- a public HTTPS website such as Google

The reporter wanted Requests to use the custom CA bundle for the local
server while still relying on the system SSL trust store for public
websites.

### Expected Result

When `REQUESTS_CA_BUNDLE` contains a custom certificate, Requests should
still be able to fall back to the system certificate chain for certificates
signed by well-known public root CAs.

### Actual Result

When `REQUESTS_CA_BUNDLE` was set to the custom certificate, a request to
Google failed with:

    SSL: CERTIFICATE_VERIFY_FAILED

The failure occurred even though Google's certificate was signed by a
well-known root CA.

## Reproduction

The reporter created a self-signed certificate for a local HTTPS server
and set:

    REQUESTS_CA_BUNDLE=cert.pem

A request was then made using:

    requests.get("https://google.com")

The request failed with an SSL certificate verification error.

The traceback showed the error propagating through:

- urllib3 connection handling
- `requests.adapters`
- `requests.api`
- `requests.sessions`

and eventually becoming:

    requests.exceptions.SSLError

## Environment

- Operating System: macOS Sierra 10.12.3
- OpenSSL: 0.9.8zh
- Requests: 2.12.1 / 2.13.0
- Python: 3.6.0

## Key Technical Details

The issue involves:

- `REQUESTS_CA_BUNDLE`
- system CA certificates
- SSL certificate verification
- custom CA bundles
- Python 3.6
- Requests
- urllib3
- HTTPS connections

The important behavior is that setting `REQUESTS_CA_BUNDLE` causes Requests
to use the specified CA bundle for certificate verification.

Requests documentation states that `REQUESTS_CA_BUNDLE` can specify a CA
bundle and that `CURL_CA_BUNDLE` is used as a fallback if
`REQUESTS_CA_BUNDLE` is not set.

## Error

The important error reported was:

    ssl.SSLError: [SSL: CERTIFICATE_VERIFY_FAILED]
    certificate verify failed (_ssl.c:749)

This was eventually surfaced by Requests as:

    requests.exceptions.SSLError

## Key Technical Concepts

- `REQUESTS_CA_BUNDLE`
- `CURL_CA_BUNDLE`
- CA bundles
- system certificate store
- SSL certificate verification
- `requests.exceptions.SSLError`
- `requests.Session`
- urllib3
- HTTPS

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example for situations where a
custom `REQUESTS_CA_BUNDLE` interacts with the system certificate trust
chain.

## Relevance to Requests Code

This issue is closely related to Requests' certificate and environment
configuration, including:

- `requests.utils`
- certificate bundle selection
- environment variables
- SSL verification
- `Session.merge_environment_settings()`
