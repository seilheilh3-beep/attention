"""The data API is usable without any GUI dependency."""
from .store import Store
from .adapters import read_records, register

__all__ = ["Store", "read_records", "register"]
