import "./radio-font.js";

const list = document.getElementById("release-list");
const status = document.getElementById("release-status");
const back = document.querySelector(".release-back");
const dates = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "long",
  timeZone: "UTC",
});
let visibleNotes;
let refreshing = false;

if (location.hash === "#desde-radio") {
  history.replaceState({ ...history.state, openedFromRadio: true }, "", location.pathname + location.search);
}

back.addEventListener("click", (event) => {
  if (!history.state?.openedFromRadio || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  window.close();
  if (window.closed) event.preventDefault();
});

function renderNotes(releases) {
  const content = document.createDocumentFragment();
  for (const { date, version, changes } of releases) {
    const article = document.createElement("article");
    const heading = document.createElement("h2");
    const day = document.createElement("time");
    const revision = document.createElement("span");
    const notes = document.createElement("ul");
    article.className = "release-note";
    day.dateTime = date;
    day.textContent = dates.format(new Date(`${date}T00:00:00Z`));
    revision.className = "release-version";
    revision.textContent = `Versión ${version}`;

    for (const change of changes) {
      const { text, cover } = typeof change === "string" ? { text: change } : change ?? {};
      if (typeof text !== "string") continue;
      const item = document.createElement("li");
      item.textContent = text;
      if (typeof cover === "string" && /^assets\/covers\/[\w-]+\.webp$/.test(cover)) {
        const artwork = document.createElement("img");
        artwork.className = "release-note-cover";
        artwork.alt = "";
        artwork.width = artwork.height = 64;
        artwork.loading = "lazy";
        artwork.addEventListener("error", () => {
          artwork.remove();
          item.classList.remove("release-note-with-cover");
        }, { once: true });
        artwork.src = cover;
        item.className = "release-note-with-cover";
        item.prepend(artwork);
      }
      notes.append(item);
    }

    heading.append(day, revision);
    article.append(heading, notes);
    content.append(article);
  }
  list.replaceChildren(content);
}

async function refreshNotes() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  try {
    const source = new URL("release-notes.json", document.baseURI);
    source.searchParams.set("releases", Date.now());
    const response = await fetch(source, { cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!response.ok) throw new Error("No se pudieron leer las notas.");
    const { releases } = await response.json();
    const notes = JSON.stringify(releases);
    if (notes !== visibleNotes) {
      renderNotes(releases);
      visibleNotes = notes;
    }
    status.hidden = releases.length > 0;
    if (!releases.length) status.textContent = "Aún no hay notas de parche.";
  } catch {
    if (visibleNotes === undefined) status.textContent = "No se pudieron cargar las notas. Volveremos a intentarlo.";
  } finally {
    refreshing = false;
  }
}

void refreshNotes();
setInterval(refreshNotes, 30000);
window.addEventListener("focus", refreshNotes);
document.addEventListener("visibilitychange", refreshNotes);
