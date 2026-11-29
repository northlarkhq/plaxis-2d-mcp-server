"""Errors the helper reports back to the server."""


class HelperError(Exception):
    """A failure with a stable code, a message for the user and optional details."""

    def __init__(self, code, message, details=None, retryable=False):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.details = details
        self.retryable = retryable

    def as_dict(self):
        out = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.details is not None:
            out["details"] = self.details
        return out


def plaxis_text(exc):
    """The useful line of a PLAXIS scripting exception (its own words), without the noise."""

    text = str(exc).replace("\r", "")
    text = text.replace("Unsuccessful command:", "").strip()
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return " ".join(lines)[:600] if lines else exc.__class__.__name__


def from_plaxis(exc, message, code="PLAXIS_ERROR"):
    """Wrap an exception raised by PLAXIS, keeping PLAXIS's reason in the message."""

    if isinstance(exc, HelperError):
        return exc
    return HelperError(code, "%s PLAXIS said: %s" % (message, plaxis_text(exc)))
