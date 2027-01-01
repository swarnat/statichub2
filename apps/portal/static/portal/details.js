// Aufgeklappte Bereiche mit ID bleiben offen, wenn HTMX den Status erneuert.
"use strict";

(() => {
  let open = [];

  document.addEventListener("htmx:beforeSwap", () => {
    open = [...document.querySelectorAll("details[id][open]")].map((item) => item.id);
  });

  // Auf schmalen Bildschirmen ist die Navigation seitlich scrollbar: aktiven Bereich zeigen.
  const showCurrent = () => {
    const link = document.querySelector("#domain-nav [aria-current=page]");
    if (link) link.parentElement.scrollLeft = link.offsetLeft - link.parentElement.offsetLeft - 16;
  };
  showCurrent();
  document.addEventListener("htmx:oobAfterSwap", showCurrent);

  // Ein Verweis auf einen zugeklappten Bereich öffnet ihn.
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.('a[href^="#"]');
    const target = link && document.getElementById(link.hash.slice(1));
    if (target instanceof HTMLDetailsElement) target.open = true;
  });

  document.addEventListener("htmx:afterSwap", () => {
    for (const id of open) {
      document.getElementById(id)?.setAttribute("open", "");
    }
  });
})();
