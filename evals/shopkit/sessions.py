"""Login sessions, kept in memory."""

import random
import string
import time

TTL_SECONDS = 3600
TOKEN_LENGTH = 32

_sessions = {}


def create_session(user_id, now=None):
    """Start a session and return its secret token."""
    alphabet = string.ascii_letters + string.digits
    token = "".join(random.choice(alphabet) for _ in range(TOKEN_LENGTH))
    created = time.time() if now is None else now
    _sessions[token] = (user_id, created)
    return token


def user_for(token, now=None):
    """The user this token belongs to, or None if it is unknown or expired."""
    if token not in _sessions:
        return None
    user_id, created = _sessions[token]
    now = time.time() if now is None else now
    if now - created > TTL_SECONDS:
        del _sessions[token]
        return None
    return user_id
