"""Quellcode-Änderungen im KI-Editor nach Dateien und Zeilenart."""

from apps.portal.templatetags.portal_diff import diff_files

DIFF = """--- a/content/_index.md
+++ b/content/_index.md
@@ -1,2 +1,2 @@
 bleibt
--- alter Trenner
+++ neuer Trenner
--- /dev/null
+++ b/data/neu.json
@@ -0,0 +1 @@
+{}
\\ No newline at end of file
"""


def test_diff_is_split_by_file() -> None:
    files = diff_files(DIFF)
    assert [file.name for file in files] == ["content/_index.md", "data/neu.json"]
    assert files[0].lines == [
        ("meta", "@@ -1,2 +1,2 @@"),
        ("", " bleibt"),
        # Inhalte, die wie ein Dateikopf aussehen, bleiben Zeilen der Datei.
        ("del", "--- alter Trenner"),
        ("add", "+++ neuer Trenner"),
    ]
    assert ("add", "+{}") in files[1].lines


def test_text_without_file_header() -> None:
    assert diff_files("+neu")[0].lines == [("add", "+neu")]
