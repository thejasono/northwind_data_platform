from __future__ import annotations

from contextvars import ContextVar, Token

REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)


def set_request_id(request_id: str) -> Token:
    """Set the request_id for the current context."""
    # Sets the request ID for the *current* context (this request/task).
    # Returns a Token that captures the previous value so it can be restored.
    # This is important for cleanup (e.g., after request handling finishes).
    # Can you re-explain what Token is and how it works exactly?
    return REQUEST_ID.set(request_id)


def get_request_id() -> str | None:
    """Get the request_id for the current context."""
    # Reads the request ID from the current context.
    # If nothing has been set in this context, returns the default (None).
    return REQUEST_ID.get()


def reset_request_id(token: Token) -> None:
    """Reset the request_id context variable."""
    # Restores the ContextVar to its previous value using the Token
    # returned by set_request_id(). This prevents leaking request IDs
    # across nested contexts or reused execution scopes.
    try:
        REQUEST_ID.reset(token)
    except Exception:  # pragma: no cover - defensive reset
        # Defensive: if reset fails (e.g., invalid token), swallow the error
        # so logging/cleanup doesn’t crash the request.
        pass
