from __future__ import annotations

from typing import Mapping

SENSITIVE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "x-api-key",
    "cookie",
    "set-cookie",
}

SENSITIVE_QUERY_PARAMS = {
    "token",
    "key",
    "password",
    "secret",
    "api_key",
    "api-key",
    "access_token",
    "refresh_token",
}


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Redact sensitive headers before logging."""
    # Purpose: avoid logging secrets by masking known sensitive header values.
    # Mapping[str, str] is a type hint: any mapping-like object (not just dict)
    # whose keys and values are strings. It's for static checking/readability, not runtime enforcement.

    # we are doing a dict comphrension here that has the syntax of:
    # { key_expr: value_expr for item in iterable }
    # and we are cyclying through every dict in the parameters (so headers)
    # the end result is a new dict with the same keys and redacted or original values.

    return {
        # For each header key/value pair, keep the same key but possibly change the value.
        key: (
            "***redacted***"  # Replace sensitive values to avoid leaking secrets in logs. So instead of just going value with we use ***redacted*** to avoid leaking sensitive data in the logs
            # The placeholder shows the header existed while hiding its real value.
            if key.lower()
            in SENSITIVE_HEADERS  # Case-insensitive match for known sensitive headers.
            else value  # Otherwise keep the original value unchanged.
        )
        for key, value in headers.items()  # Iterate over each (key, value) pair in the mapping.
    }


def redact_query_params(params: Mapping[str, str]) -> dict[str, str]:
    """Redact sensitive query parameters before logging."""
    # Purpose: avoid logging secrets embedded in URL query parameters (tokens, passwords, etc.).
    # Mapping[str, str] is a type hint: accepts any mapping-like object (not only dict)
    # whose keys and values are strings. It helps type checkers and readers.

    # same as before - we are doing a dict comphrension here and we are cycling through every (key, value) pair in the mapping.
    # the end result is a new dict with the same keys and redacted or original values.
    return {
        # For each query param key/value pair, keep the same key but possibly change the value.
        key: (
            "***redacted***"  # Replace sensitive values to prevent leaking credentials in logs.
            # The placeholder preserves that the param existed without exposing its real value.
            if key.lower()
            in SENSITIVE_QUERY_PARAMS  # Case-insensitive match against sensitive list.
            else value  # Otherwise keep the original value unchanged.
        )
        for key, value in params.items()  # Iterate over each (key, value) pair in the mapping.
    }
