// Öffnet Screenshots in einem Dialog. Ohne JavaScript bleibt der Link zum Bild.
const shots = [...document.querySelectorAll("a.shot")];
const dialog = document.createElement("dialog");
dialog.className = "lightbox";
dialog.setAttribute("aria-label", "Screenshot");
dialog.innerHTML = `<figure><img alt=""><figcaption aria-live="polite"></figcaption></figure>
<button type="button" class="close" aria-label="Schließen">×</button>
<button type="button" class="prev" aria-label="Vorheriges Bild">‹</button>
<button type="button" class="next" aria-label="Nächstes Bild">›</button>`;
document.body.append(dialog);
const image = dialog.querySelector("img");
const caption = dialog.querySelector("figcaption");
let current = 0;

function show(index) {
  current = (index + shots.length) % shots.length;
  const source = shots[current].querySelector("img");
  image.src = source.src;
  image.alt = source.alt;
  caption.textContent = `${shots[current].dataset.title} (${current + 1} von ${shots.length})`;
}

shots.forEach((link, index) =>
  link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    show(index);
    dialog.showModal();
  }),
);
dialog.querySelector(".prev").addEventListener("click", () => show(current - 1));
dialog.querySelector(".next").addEventListener("click", () => show(current + 1));
dialog.addEventListener("click", (event) => {
  if (event.target !== image && !event.target.closest(".prev, .next")) dialog.close();
});
dialog.addEventListener("keydown", (event) => {
  if (event.key === "ArrowLeft") show(current - 1);
  if (event.key === "ArrowRight") show(current + 1);
});
