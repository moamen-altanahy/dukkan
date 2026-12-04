"""Vercel entry point: exposes the FastAPI app as a serverless function.

Everything under / goes here (see vercel.json), so the API, /docs and the Arabic UI are all
served by the same app. When DATABASE_URL is set the app keeps its data in Postgres, because a
serverless filesystem is read-only and does not survive between requests.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dukkan.api import app  # noqa: E402,F401
