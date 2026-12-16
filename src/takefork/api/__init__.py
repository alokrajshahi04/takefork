"""Local-only review service. Importing this module never starts a listener."""

from .app import create_app

__all__ = ["create_app"]
