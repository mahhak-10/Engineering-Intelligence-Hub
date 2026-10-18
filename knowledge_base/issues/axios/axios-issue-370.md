# Issue: Stack overflow when overwriting a default agent option

Repository: axios/axios
Issue: #370
URL: https://github.com/axios/axios/issues/370
Category: Configuration merging / Node.js agents
Status: Closed

## Problem

The report describes an Axios instance configured with a default `agent`,
followed by a request that supplies a different `agent` option. Merging the
instance defaults with the request configuration recursively traverses the
agent object after it contains circular references from a previous request.
The recursion ends with `RangeError: Maximum call stack size exceeded`.

## Configuration involved

- Set an `agent` option in the Axios instance defaults.
- Override the `agent` option in an individual request.
- Axios's deep configuration merge encounters circular references in the
  agent object.

The issue report concerns how a Node.js agent object is handled while request
and instance configuration are merged. It is unrelated to request
cancellation.
