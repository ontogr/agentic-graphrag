"""Lifetime settings of the shared graph owner."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class OwnerSettings(BaseSettings):
    """Lifetime settings of one graph owner process.

    Attributes:
        idle_seconds: How long the owner waits with no session, running job or
            waiting job before it exits. Env: ``AGRAG_OWNER_IDLE_SECONDS``.
    """

    model_config = SettingsConfigDict(
        env_prefix="AGRAG_OWNER_", env_file=".env", extra="ignore"
    )

    idle_seconds: float = Field(default=300.0, gt=0)
