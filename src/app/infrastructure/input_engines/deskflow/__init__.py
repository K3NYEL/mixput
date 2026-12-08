"""Deskflow launcher integration.

Mixput opens Deskflow's GUI but does not configure, authenticate, or supervise sessions.
"""
from .manager import DeskflowError, DeskflowManager

__all__ = ["DeskflowError", "DeskflowManager"]
