"""Recognized literal credential patterns shared by source and request validation."""

import re

SECRET_VALUE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{12,}|"
    r"gsk_[A-Za-z0-9_]{12,}|AIza[A-Za-z0-9_-]{20,}|xai-[A-Za-z0-9_-]{12,}|"
    r"AKIA[A-Z0-9]{16}|-----BEGIN[^\n]*PRIVATE KEY-----[\s\S]*?"
    r"-----END[^\n]*PRIVATE KEY-----)"
)
