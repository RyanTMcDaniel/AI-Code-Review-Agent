"""A running log of what happened."""

_log = []


def record(kind, detail):
    _log.append({"kind": kind, "detail": detail})


def recent(count):
    """The last count events, newest first."""
    return _log[::-1][:count]


def clear():
    _log.clear()
