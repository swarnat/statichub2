// Fortschritt und Fehler beim Upload im KI-Editor. Der Upload selbst läuft über HTMX.
"use strict";

(() => {
  const panelOf = (event) => event.target.closest?.("[data-upload]");

  const show = (panel, text, failed) => {
    const status = panel.querySelector("[data-upload-status]");
    status.textContent = text;
    status.classList.toggle("msg-error", failed);
    status.hidden = !text;
  };

  const fail = (event) => {
    const panel = panelOf(event);
    if (!panel) return;
    panel.querySelector("progress").hidden = true;
    panel.querySelector("input[type=file]").value = "";
    const tooLarge = event.detail.xhr?.status === 413;
    show(
      panel,
      tooLarge
        ? "Die Dateien überschreiten das Uploadlimit."
        : "Upload fehlgeschlagen. Bitte Verbindung prüfen und Dateien erneut auswählen.",
      true,
    );
  };

  document.addEventListener("htmx:beforeRequest", (event) => {
    const panel = panelOf(event);
    if (!panel || event.target.type !== "file") return;
    const files = [...event.target.files];
    const large = files.find((file) => file.size > Number(panel.dataset.upload));
    if (!files.length || large) {
      event.preventDefault();
      event.target.value = "";
      if (large) show(panel, `${large.name}: Datei überschreitet das Dateilimit.`, true);
      return;
    }
    show(panel, `${files.length === 1 ? files[0].name : `${files.length} Dateien`} wird hochgeladen …`, false);
    panel.querySelector("progress").hidden = false;
  });

  document.addEventListener("htmx:xhr:progress", (event) => {
    const panel = panelOf(event);
    if (!panel || event.target.type !== "file" || !event.detail.lengthComputable) return;
    const bar = panel.querySelector("progress");
    bar.max = event.detail.total;
    bar.value = event.detail.loaded;
  });

  document.addEventListener("htmx:responseError", fail);
  document.addEventListener("htmx:sendError", fail);
})();
