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
    move(view.closest(".compare"), ((event.clientX - box.left) / box.width) * 100);
  };

  document.addEventListener("pointerdown", follow);
  document.addEventListener("pointermove", follow);

  document.addEventListener("input", (event) => {
    const range = event.target.closest?.(".compare-range input");
    if (range) move(range.closest(".compare"), Number(range.value));
  });

  // Die Aufnahme der Unterschiede markiert geänderte Pixel kräftig rot, alles andere ist verblasst.
  const changedRows = (image) => {
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(image, 0, 0);
    const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
    const marked = (i) => data[i] > 180 && data[i + 1] < 90 && data[i + 2] < 120;
    let first = 0;
    let last = data.length - 4;
    while (first < last && !marked(first)) first += 4;
    while (last > first && !marked(last)) last -= 4;
    if (first >= last) return [0, canvas.height];
    const row = canvas.width * 4;
    return [Math.floor(first / row), Math.floor(last / row) + 1];
  };

  const crop = async (compare) => {
    const image = new Image();
    image.src = compare.querySelector(".compare-difference img").src;
    await image.decode();
    const [first, last] = changedRows(image);
    const margin = 80;
    const top = Math.max(0, first - margin);
    const height = Math.min(image.naturalHeight, last + margin) - top;
    compare.style.setProperty("--crop-top", `${(top / image.naturalWidth) * 100}%`);
    compare.style.setProperty("--crop-ratio", `${image.naturalWidth} / ${height}`);
    compare.dataset.crop = "";
  };

  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-compare-crop]");
    if (!button) return;
    const compare = button.closest(".compare");
    if (button.dataset.compareCrop === "on") {
      try {
        await crop(compare);
      } catch {
        return; // Aufnahme nicht ladbar: Die ganze Seite bleibt sichtbar.
      }
    } else {
      delete compare.dataset.crop;
    }
    for (const other of compare.querySelectorAll("[data-compare-crop]")) {
      other.setAttribute("aria-pressed", String(other === button));
    }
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
