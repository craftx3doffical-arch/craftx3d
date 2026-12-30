"""Gunicorn settings, read automatically when gunicorn starts in this folder.

Render's free plan gives the whole site 512 MB of memory. Each worker is a full copy of
the site, so one worker with a few threads uses about half the memory of two workers
and still serves several visitors at once.
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = int(os.environ.get('WEB_CONCURRENCY', '1'))
threads = int(os.environ.get('GUNICORN_THREADS', '4'))
timeout = 120                 # measuring a big 3D file on the small server can take a while
graceful_timeout = 30
# Start a fresh worker now and then, so memory used by big uploads is given back.
max_requests = 1000
max_requests_jitter = 100
