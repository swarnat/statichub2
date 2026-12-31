// Aufgeklappte Bereiche mit ID bleiben offen, wenn HTMX den Status erneuert.
"use strict";

(() => {
  let open = [];

  document.addEventListener("htmx:beforeSwap", () => {
    open = [...document.querySelectorAll("details[id][open]")].map((item) => item.id);
  });

  document.addEventListener("htmx:afterSwap", () => {
    for (const id of open) {
      document.getElementById(id)?.setAttribute("open", "");
    }
  });
})();
