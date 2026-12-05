"""Gunicorn settings for the web container (values overridable by environment variables)."""
import multiprocessing
import os

bind = os.environ.get("GUNICORN_BIND", "0.0.0.0:8000")
workers = int(os.environ.get("WEB_CONCURRENCY", min(4, multiprocessing.cpu_count() * 2 + 1)))
threads = int(os.environ.get("GUNICORN_THREADS", "1"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 30
keepalive = 5
# Recycle workers regularly to contain slow memory growth (PDF rendering, images).
max_requests = 1000
max_requests_jitter = 100
worker_tmp_dir = "/dev/shm"
accesslog = "-"
errorlog = "-"
# The app only listens on the private Docker network, behind the TLS reverse proxy.
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "*")
