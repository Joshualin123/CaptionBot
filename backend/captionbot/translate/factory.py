"""Translator selection from settings."""

from __future__ import annotations

from ..settings import TranslationSettings
from .base import Translator
from .nllb import NLLBTranslator
from .passthrough import PassthroughTranslator


def create_translator(settings: TranslationSettings) -> Translator:
    engine = (settings.engine or "nllb").lower()
    if engine in ("passthrough", "none", "off"):
        return PassthroughTranslator()
    if engine in ("nllb", "nllb-200", "auto"):
        return NLLBTranslator(
            model=settings.model,
            device=settings.device,
            max_length=settings.max_length,
        )
    raise ValueError(f"unknown translation engine: {settings.engine}")
