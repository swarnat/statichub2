"""Access-Log für die Statistik, gleich auf Master und Knoten. Reine Textausgabe."""


def access_log(path: str, options: tuple[str, ...] = ()) -> str:
    """Zugangsdaten und Cookies gehören nicht ins Log, denn LogLynx speichert Header 1:1."""
    output = f"output file {path}"
    if options:
        output += " {\n" + "".join(f"\t\t\t{option}\n" for option in options) + "\t\t}"
    return (
        f"\tlog {{\n\t\t{output}\n"
        "\t\tformat filter {\n"
        "\t\t\trequest>headers>Authorization delete\n"
        "\t\t\trequest>headers>Proxy-Authorization delete\n"
        "\t\t\trequest>headers>Cookie delete\n"
        "\t\t\tresp_headers>Set-Cookie delete\n"
        "\t\t\twrap json\n"
        "\t\t}\n\t}\n"
    )
