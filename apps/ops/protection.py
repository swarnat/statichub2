"""Passwortschutz einer Live-Website, gleich auf Master und Knoten. Reine Textausgabe."""

# Die Zugangsdaten der Website gehen weder an Django noch an den Formulardienst.
STRIP_CREDENTIALS = "\n\t\t\theader_up -Authorization"


def basic_auth(hostname: str, username: str, password_hash: str) -> str:
    """Gilt vor allen `handle`-Blöcken, also auch für `/api/*` und die Baustellenseite.

    Der Browser fragt immer erst ohne Zugangsdaten an. Diese Antworten zählen nicht mit.
    """
    return f"""	basic_auth bcrypt {hostname} {{
		"{username}" {password_hash}
	}}
	handle_errors 401 {{
		log_skip
		header Cache-Control no-store
		respond "Für diese Website ist eine Anmeldung erforderlich." 401
	}}
"""
