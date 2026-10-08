# Issue: Cancellation caused by network interruption reported as timeout

Repository: axios/axios
Issue: #5533
URL: https://github.com/axios/axios/issues/5533
Category: Cancellation / Timeout / XHR Adapter
Status: Closed

## Body

### Problem

An API request is configured with a 20-second timeout.

When there is a brief network interruption after the request has been sent, the
request is canceled. However, Axios reports the error as:

    timeout of 20000ms exceeded

The reporter observed the error after approximately 5 seconds, even though the
configured timeout was 20 seconds.

### Reproduction

The reported reproduction consists of:

1. Send an API request that returns a response after approximately 10 seconds.
2. Temporarily disconnect the internet connection.
3. Restore the internet connection.
4. The interruption causes the API request to be canceled.
5. The browser console reports:

    Error: timeout of 20000ms exceeded

The cancellation can also be observed in the browser's network tab.

### Expected Behavior

The API request should be canceled because of the network interruption and
should report an error that explains why the request was canceled.

A timeout error should only occur when the configured request timeout is
actually exceeded.

### Axios Configuration

The application creates an Axios client with:

    timeout: 20000

The application also uses request and response interceptors.

The response interceptor checks HTTP 401 responses and handles expired JWT
tokens and invalid credentials.

### Adapter

The issue was reported using the:

    XHR

adapter.

## Environment

- Axios: 0.18.1
- Adapter: XHR
- Browser: Chrome
- Browser version: 108.0.5359.124
- Node.js: 17.6.0
- Operating System: Ubuntu 22.04.1 LTS
- React: 17.0.1

## Observed Error

The reported error was:

    Error: timeout of 20000ms exceeded

The reporter expected the error to identify the network interruption or
cancellation rather than reporting a timeout.

## Key Technical Concepts

- Axios request timeout
- Network interruption
- Request cancellation
- XHR adapter
- Axios interceptors
- `timeout`
- Request error handling
- Browser network connectivity
- `ECONNABORTED`
- Axios error messages

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example involving the distinction
between network interruption, request cancellation, and timeout errors.

## Relevance to Axios Code

This issue is related to Axios request dispatching and adapter-level error
handling, particularly behavior implemented by the XHR adapter.

It can be used to test whether a retrieval system can connect an issue about
timeout/cancellation behavior with the corresponding Axios adapter and error
handling code.