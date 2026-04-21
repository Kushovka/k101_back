"""
Minimal conftest for unit tests.
Does NOT import the full app — unit tests use AsyncMock directly.
"""
import sys
import os

# Add web_api root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
