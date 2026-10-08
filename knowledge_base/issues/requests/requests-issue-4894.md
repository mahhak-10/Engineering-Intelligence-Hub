# Issue: Timeout in session chunked requests lead to subsequent request timeout

Repository: psf/requests
Issue: #4894
URL: https://github.com/psf/requests/issues/4894
Category: Timeout / Sessions
Status: Closed

## Body

### Expected Result

Requests in the same session should not interfere with one another.

### Actual Result

A slow response from a chunked request causes a subsequent request to fail with a timeout, even when the correct response is received before the timeout is reached.

### Reproduction

The issue was reproduced using a local HTTP server and the Python Requests library.

The test performs two types of requests:

1. A normal GET request with a timeout.
2. A POST request whose response is sent slowly using chunked transfer encoding.

The same sequence was tested both with and without a `requests.Session()`.

When the requests are performed without a Session, the requests behave independently.

When using a Session, a chunked request can cause a subsequent GET request to fail with a `ReadTimeout`.

### Observed Behavior

The issue report notes that chunked requests do not time out themselves, but they cause the subsequent request using the same Session to fail.

The observed sequence includes:

- POST chunked response
- GET normal response
- POST chunked response
- GET request timing out
- `ReadTimeout` raised for the GET request

The timeout occurs even though the server responds within the configured timeout in the relevant request sequence.

### Environment

The issue was reported using:

- Python: 3.6.7
- Requests: 2.20.0
- Implementation: CPython
- Platform: Windows / AMD64

## Key Technical Details

The issue is related to the interaction between:

- `requests.Session()`
- chunked HTTP responses
- request timeouts
- connection reuse
- subsequent requests made using the same session

The issue demonstrates that behavior of one request can affect a later request when connections are reused through a Session.

## Key Comments

No additional comments are included in the captured issue screenshots.

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example involving Requests Sessions, connection reuse, chunked responses, and timeout behavior.