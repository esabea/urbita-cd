"""Trusted local database targets; never selected by queue payloads."""
from dataclasses import dataclass

@dataclass(frozen=True)
class DatabaseTarget:
    container: str
    database: str
    schema: str
    user: str

FINANCE = DatabaseTarget("vps-services-postgres-1", "urbita", "finance", "services_admin")
