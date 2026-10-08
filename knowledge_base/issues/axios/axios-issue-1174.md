# Issue: Intercept timeout errors

Repository: axios/axios
Issue: #1174
URL: https://github.com/axios/axios/issues/1174
Category: Interceptors / Timeout / Error Handling
Status: Closed

## Body

### Problem

The reporter wants to handle timeout errors using an Axios response
interceptor.

The application already uses an interceptor to process errors returned by
Axios requests, but the reporter wants to distinguish timeout errors from
other types of request failures.

### Expected Behavior

The response interceptor should be able to identify when a request failed
because the configured Axios timeout was exceeded.

The application should then be able to perform specific handling for the
timeout condition.

### Axios Timeout

Axios supports configuring a request timeout using:

    timeout

When the configured timeout is exceeded, Axios rejects the request with an
error.

The reporter wants to identify this error inside the response interceptor.

## Error Handling

Axios response interceptors can receive rejected requests through the error
handler:

    axios.interceptors.response.use(
        function (response) {
            return response;
        },
        function (error) {
            // handle error
            return Promise.reject(error);
        }
    );

The timeout error can therefore be inspected inside the rejected-response
handler.

## Key Technical Details

The issue involves the interaction between:

- Axios request timeout
- response interceptors
- rejected promises
- Axios errors
- error handling
- HTTP request failures

The important distinction is between handling an error globally through an
interceptor and handling individual request failures.

## Timeout Identification

Axios timeout failures contain information in the Axios error object that can
be inspected by the application.

Relevant error properties may include:

- `error.message`
- `error.code`
- `error.config`
- `error.request`

The error code is particularly useful for distinguishing timeout-related
failures from ordinary HTTP response errors.

## Key Technical Concepts

- `axios.interceptors.response`
- response interceptor
- rejected response handler
- `timeout`
- Axios error object
- `error.code`
- `error.message`
- Promise rejection
- request failure handling

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example for handling timeout errors
through Axios response interceptors.

## Relevance to Axios Code

This issue connects directly to Axios's interceptor and error-handling
implementation.

Relevant curated source files include:

- `InterceptorManager.js`
- `AxiosError.js`
- `dispatchRequest.js`

A RAG query about handling Axios timeout errors should be able to retrieve
both this issue and the relevant implementation files.