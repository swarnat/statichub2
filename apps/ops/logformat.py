"""Access-Log für die Statistik, gleich auf Master und Knoten. Reine Textausgabe."""

# Merkt sich im Browser, dass seine Zugriffe auf dieser Website nicht zählen.
OPT_OUT_COOKIE = "statichub_uncounted"
OPT_OUT_PATH = "/.well-known/statichub/nicht-zaehlen"
OPT_IN_PATH = "/.well-known/statichub/zaehlen"
# Werkzeuge aus CI und Überwachung nennen sich am Anfang der Browserkennung, ferngesteuerte
# Browser mittendrin.
_TOOLS = (
    "curl|wget|httpie|python-requests|python-urllib|python-httpx|aiohttp|go-http-client|"
    "node|node-fetch|undici|axios|got|playwright|github-actions|gitlab"
)
_HEADLESS = "headlesschrome|chrome-lighthouse|cypress|puppeteer"
_COOKIE_AGE = 400 * 24 * 60 * 60  # länger speichern Browser nicht


def _answer(path: str, age: int, text: str) -> str:
    cookie = f"{OPT_OUT_COOKIE}=1; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Lax"
    return f"""	handle {path} {{
		log_skip
		header Cache-Control no-store
		header Set-Cookie "{cookie}"
		respond "{text}" 200
	}}
"""


def _uncounted() -> str:
    return (
        f"""	@tools header_regexp User-Agent "(?i)^({_TOOLS})([/ ]|$)|{_HEADLESS}"
	log_skip @tools
	@optout header_regexp Cookie "(^|;\\s*){OPT_OUT_COOKIE}=1(;|$)"
	log_skip @optout
"""
        + _answer(OPT_OUT_PATH, _COOKIE_AGE, "Dieser Browser zählt hier nicht mehr mit.")
        + _answer(OPT_IN_PATH, 0, "Dieser Browser zählt hier wieder mit.")
    )


def access_log(path: str, options: tuple[str, ...] = ()) -> str:
    """Zugangsdaten und Cookies gehören nicht ins Log, denn LogLynx speichert Header 1:1."""
    output = f"output file {path}"
    if options:
        output += " {\n" + "".join(f"\t\t\t{option}\n" for option in options) + "\t\t}"
    return _uncounted() + (
        f"\tlog {{\n\t\t{output}\n"
        "\t\tformat filter {\n"
        "\t\t\trequest>headers>Authorization delete\n"
        "\t\t\trequest>headers>Proxy-Authorization delete\n"
        "\t\t\trequest>headers>Cookie delete\n"
        "\t\t\tresp_headers>Set-Cookie delete\n"
        "\t\t\tuser_id delete\n"
        "\t\t\twrap json\n"
        "\t\t}\n\t}\n"
    )
