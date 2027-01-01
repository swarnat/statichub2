// Passwörter anzeigen und kopieren. Ohne JavaScript steht der Wert offen in der Seite.
"use strict";

document.addEventListener("click", async (event) => {
  const button = event.target.closest?.("[data-password]");
  if (!button) return;
  const box = button.closest(".password");
  if (button.dataset.password === "show") {
    const shown = box.toggleAttribute("data-shown");
    button.textContent = shown ? "Verbergen" : "Anzeigen";
    return;
  }
  try {
    await navigator.clipboard.writeText(box.querySelector("code").textContent);
    button.textContent = "Kopiert";
  } catch {
    // Ohne HTTPS oder Freigabe gibt es keine Zwischenablage. Dann lässt sich der Wert markieren.
    box.setAttribute("data-shown", "");
    box.querySelector("[data-password=show]").textContent = "Verbergen";
    getSelection().selectAllChildren(box.querySelector("code"));
  }
});
