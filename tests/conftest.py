"""Test environment defaults.

These values are required only to import the application; unit tests never
open a database connection. Real credentials must never be committed.
"""

import os

os.environ["APP_ENV"] = "local"
os.environ["DATABASE_URL"] = (
    "postgresql+psycopg://test:test@localhost:5432/test"
)
os.environ["AI_PROVIDER"] = "mock"
os.environ["WHATSAPP_PROVIDER"] = "mock"
os.environ["WHATSAPP_VERIFY_TOKEN"] = "test-verify-token"
os.environ["WHATSAPP_APP_SECRET"] = "test-app-secret"
os.environ["WHATSAPP_VERIFY_SIGNATURE"] = "true"
