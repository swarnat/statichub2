"""Strenger TLS-Kontext für ausgehende Verbindungen (http_read und SMTP)."""

import ssl


def strict_context() -> ssl.SSLContext:
    """Prüft Zertifikatskette und Hostname und verlangt mindestens TLS 1.2."""
    context = ssl.create_default_context()
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context
