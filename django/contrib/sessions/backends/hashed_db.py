import hashlib
import re

from django.contrib.sessions.backends.db import SessionStore as DatabaseSessionStore
from django.utils import timezone


class SessionStore(DatabaseSessionStore):
    """Database sessions with distinct browser and storage keys."""

    def _random_session_key(self):
        return "v1." + super()._random_session_key()

    def _validate_session_key(self, key):
        return isinstance(key, str) and bool(
            re.fullmatch(r"(?:v1\.)?[a-z0-9]{32}", key)
        )

    def _model_and_key(self, session_key):
        from django.contrib.sessions.models import HashedSession

        if not self._validate_session_key(session_key):
            return HashedSession, None
        if session_key.startswith("v1."):
            # Fit the session model's 40-character primary key (160 bits).
            return (
                HashedSession,
                hashlib.sha256(session_key.encode("ascii")).hexdigest()[:40],
            )
        # Existing Django cookies retain their rows until rotation or expiry.
        return self.model, session_key

    @classmethod
    def clear_expired(cls):
        from django.contrib.sessions.models import HashedSession

        super().clear_expired()
        HashedSession.objects.filter(expire_date__lt=timezone.now()).delete()

    @classmethod
    async def aclear_expired(cls):
        from django.contrib.sessions.models import HashedSession

        await super().aclear_expired()
        await HashedSession.objects.filter(expire_date__lt=timezone.now()).adelete()
