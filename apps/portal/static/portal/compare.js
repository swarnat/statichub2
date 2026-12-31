// Bildvergleich im KI-Editor. Ohne JavaScript stehen alle Aufnahmen nebeneinander.
"use strict";

(() => {
  document.documentElement.classList.add("js");

  const move = (compare, percent) => {
    const value = Math.min(100, Math.max(0, percent));
    compare.querySelector("input[type=range]").value = value;
    compare.style.setProperty("--pos", `${value}%`);
  };

  const follow = (event) => {
    const view = event.target.closest?.(".compare[data-mode=slider] .compare-view");
    if (!view || !(event.buttons & 1) || event.target.closest("a")) return;
    const box = view.getBoundingClientRect();
    move(view.parentElement, ((event.clientX - box.left) / box.width) * 100);
  };

  document.addEventListener("pointerdown", follow);
  document.addEventListener("pointermove", follow);

  document.addEventListener("input", (event) => {
    const range = event.target.closest?.(".compare-range input");
    if (range) move(range.closest(".compare"), Number(range.value));
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-compare-mode]");
    if (!button) return;
    const compare = button.closest(".compare");
    compare.dataset.mode = button.dataset.compareMode;
    for (const other of compare.querySelectorAll("[data-compare-mode]")) {
      other.setAttribute("aria-pressed", String(other === button));
    }
  });
})();
