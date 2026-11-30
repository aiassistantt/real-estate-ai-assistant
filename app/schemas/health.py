"""Health endpoint schemas."""

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(examples=["ok"])
    service: str
    version: str
    environment: str
