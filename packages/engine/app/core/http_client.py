"""Reuse HTTPX's verified trust store without sharing clients, cookies or credentials."""
from functools import lru_cache
import os
import ssl
import threading

import httpx


_initialization = threading.Lock()


@lru_cache(maxsize=1)
def _trust_store(cafile: str | None, capath: str | None) -> ssl.SSLContext:
    # HTTPX respects SSL_CERT_FILE / SSL_CERT_DIR and defaults to its own CA bundle.
    # Its transport would otherwise reread the entire file for every proxy mount.
    return httpx.create_ssl_context()


def client_options() -> dict[str, ssl.SSLContext]:
    with _initialization:
        return {"verify": _trust_store(os.getenv("SSL_CERT_FILE"), os.getenv("SSL_CERT_DIR"))}
