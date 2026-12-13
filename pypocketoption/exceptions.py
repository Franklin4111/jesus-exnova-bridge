"""pypocketoption exceptions module."""

class PocketOptionError(Exception):
    """Base exception for all Pocket Option errors."""
    pass

class AuthenticationError(PocketOptionError):
    """Raised when authentication fails."""
    pass

class PocketOptionConnectionError(PocketOptionError, ConnectionError):
    """Raised when WebSocket or network connection fails."""
    pass

# For backwards compatibility
ConnectionError = PocketOptionConnectionError

class OrderError(PocketOptionError):
    """Raised when placing or checking an order fails."""
    pass

class WebSocketError(PocketOptionError):
    """Raised when a WebSocket protocol or send/receive error occurs."""
    pass

class InvalidParameterError(PocketOptionError):
    """Raised when invalid parameters are supplied."""
    pass
