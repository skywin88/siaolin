"""
Taxonomy models module for MeoPhim.
Re-exports Category for backward compatibility and clean architectural separation.
"""
from core.models.movies import Category

__all__ = ['Category']
