# Issue: ConnectionError raised instead of ReadTimeout

Repository: psf/requests
Issue: #5430
URL: https://github.com/psf/requests/issues/5430
Category: Timeout / Error Handling
Status: Open

## Body

### Problem

When a temporary network disconnect occurs while using `Session.get()` without a timeout, the client may hang indefinitely without raising an exception.

When the `timeout` keyword argument is used, Requests raises a `ConnectionError` containing the message "Read timed out." instead of raising the expected `ReadTimeout` exception.

The issue report questions why a `ConnectionError` is raised when the underlying error is a `urllib3.exceptions.ReadTimeoutError`.

### Example Configuration

The reported application uses:

- `requests.Session()`
- `HTTPAdapter`
- `Retry(total=10, connect=10, read=10, backoff_factor=1)`
- `timeout=(30, 30)`
- HTTPS requests
- `raise_for_status()`

The application catches `ReadTimeout` separately from `ConnectionError`.

Because the timeout is reported as a `ConnectionError`, the reporter was checking the exception message using a regular expression to determine whether the error was actually a read timeout.

## Expected Result

A `requests.exceptions.ReadTimeout` should be raised when the request times out while reading the response.

## Actual Result

A `requests.exceptions.ConnectionError` is raised with the message:

"Read timed out."

The underlying exception is `urllib3.exceptions.ReadTimeoutError`.

## Technical Details

The issue occurs while reading response content.

In `requests.models`, the response streaming logic catches `ReadTimeoutError` and raises `ConnectionError`:

    except ReadTimeoutError as e:
        raise ConnectionError(e)

The reported traceback shows the timeout occurring while reading a chunked HTTP response.

The exception propagates through:

- `requests.models.generate()`
- `requests.models.iter_content()`
- `requests.models.content`
- `requests.sessions.Session.send()`
- `requests.sessions.Session.get()`

## Environment

Reported environment:

- Python: 3.7.7
- Requests: 2.23.0
- urllib3: 1.24.3
- CPython
- macOS / Darwin 19.4.0
- OpenSSL: 1.1.1f
- idna: 2.7
- chardet: 3.0.4

## Key Technical Concepts

- `Session.get()`
- Request timeouts
- `ReadTimeout`
- `ConnectionError`
- `urllib3.exceptions.ReadTimeoutError`
- `HTTPAdapter`
- Retry configuration
- Response streaming
- `iter_content()`
- `requests.models.generate()`

## Resolution / Status

The GitHub issue is currently marked as open.

No confirmed resolution is recorded in the issue content used for this corpus.