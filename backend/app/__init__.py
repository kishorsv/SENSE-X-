"""SENSE-X backend package.

Load environment files *before* any module reads configuration, so
``DATABASE_URL`` / ``SUPABASE_*`` / ``AI_API_KEY`` work without exporting them
in the shell.  ``.env.local`` wins over ``.env`` (both are git-ignored).
"""
from __future__ import annotations

import os

_here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:  # python-dotenv is optional - the app runs fine without it
    from dotenv import load_dotenv as _load_dotenv
except Exception:  # pragma: no cover
    _load_dotenv = None

if _load_dotenv is not None:
    _load_dotenv(os.path.join(_here, ".env"), override=False)
    _load_dotenv(os.path.join(_here, ".env.local"), override=False)
