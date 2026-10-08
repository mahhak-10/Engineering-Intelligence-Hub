# Issue: Cancel requests

Repository: axios/axios
Issue: #370
URL: https://github.com/axios/axios/issues/370
Category: Cancellation / Error Handling
Status: Closed

## Body

### Problem

The issue discusses how to cancel an Axios request that is already in
progress.

The application needs a way to stop an HTTP request before the request has
completed.

### Expected Behavior

An Axios request should be cancelable after it has been started.

The application should be able to explicitly cancel an outstanding request
when it is no longer needed.

### Cancellation Mechanism

Axios provides request cancellation through its cancellation API.

A cancellation token can be associated with an Axios request:

    axios.get(url, {
        cancelToken: source.token
    });

The request can then be canceled by calling:

    source.cancel();

The cancellation token allows the request and the code controlling the
request to communicate that the operation should be aborted.

## Error Handling

When a request is canceled, Axios rejects the request rather than returning
a normal HTTP response.

The application can determine whether the rejection was caused by
cancellation.

Axios provides cancellation-specific error handling so that cancellation
can be distinguished from other request failures.

## Key Technical Details

The issue involves:

- request cancellation
- cancellation tokens
- aborting an active request
- rejected promises
- Axios error handling
- distinguishing cancellation from other errors

Cancellation is different from an HTTP error because the server may not
have returned an HTTP response at the time the request is canceled.

## Example

A typical cancellation flow is:

    const CancelToken = axios.CancelToken;
    const source = CancelToken.source();

    axios.get('/user/12345', {
        cancelToken: source.token
    })
    .then(function (response) {
        console.log(response);
    })
    .catch(function (error) {
        if (axios.isCancel(error)) {
            console.log('Request canceled');
        }
    });

    source.cancel('Operation canceled by the user.');

The application can therefore handle cancellation separately from ordinary
request errors.

## Key Technical Concepts

- `CancelToken`
- cancellation source
- `cancelToken`
- `source.cancel()`
- `axios.isCancel()`
- request abortion
- Promise rejection
- Axios error handling
- request lifecycle

## Resolution / Status

The GitHub issue is marked as closed.

The issue is useful as a troubleshooting example for understanding how Axios
handles cancellation and how applications can distinguish cancellation
errors from other failures.

## Relevance to Axios Code

This issue is related to Axios cancellation and request-dispatching logic.

Relevant concepts in the curated Axios source include:

- request dispatching
- cancellation
- error handling
- request configuration

A RAG query about canceling an Axios request should be able to retrieve this
issue together with the relevant Axios implementation and documentation.