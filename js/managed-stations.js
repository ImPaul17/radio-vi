import { serviceFetch } from "./media-access.js";
import { mediaUrl } from "./media-url.js";
import { renderStationName } from "./station-name.js";

const labels = new Map([["extra", "Extra Radio"], ["radio", "Radio"], ["demand", "Bajo Demanda"]]);
const refreshInterval = 4000;
const privateCovers = new Map();

// An <img> cannot send the Pages session header. Keep private artwork in this tab.
async function privateCover(path) {
  if (!privateCovers.has(path)) {
    const response = await serviceFetch(mediaUrl(path), { cache: "no-store", signal: AbortSignal.timeout(6000) });
    if (!response.ok) throw new Error("Portada no disponible");
    const artwork = await response.blob();
    if (!privateCovers.has(path)) privateCovers.set(path, URL.createObjectURL(artwork));
  }
  return privateCovers.get(path);
}

export async function fetchStationCatalogue() {
  const response = await serviceFetch(mediaUrl("api/catalog"), { cache: "no-store", signal: AbortSignal.timeout(6000) });
  if (!response.ok) throw new Error("Catálogo no disponible");
  const { stations, builtIn, libraryVersion } = await response.json();
  if (!Array.isArray(stations)) throw new Error("Catálogo no válido");
  const incoming = new Map();

  function add(record, builtin) {
    const { id, section, cover, scene, monogram } = record ?? {};
    const name = builtin ? record?.name : record?.title;
    const image = builtin ? cover : `assets/covers/${cover}`;
    const idPattern = builtin ? /^[a-z0-9][a-z0-9-]{0,62}$/ : /^managed-[a-z0-9-]{1,40}$/;
    if (typeof id !== "string" || !idPattern.test(id) || typeof name !== "string" || !name.trim() ||
        !labels.has(section) || typeof image !== "string") return;
    const gold = builtin && record.gold === true;
    if (gold) {
      const folder = `media/radio-local/extra-radio/${id}/`;
      if (!image.startsWith(folder) || !/^[a-z0-9-]+\.webp$/.test(image.slice(folder.length))) return;
    } else if (!/^assets\/covers\/\d+-[a-z0-9-]+\.webp$/.test(image)) return;
    incoming.set(id, { id, name, mode: section, section: labels.get(section),
      scene: builtin && Number.isInteger(scene) && scene >= 0 && scene < 6 ? scene : 2,
      cover: gold ? image : mediaUrl(image).href, gold, release: gold ? record.release : undefined,
      monogram: builtin && typeof monogram === "string" ? monogram : name.trim().slice(0, 2).toUpperCase(),
      announce: builtin && record.announce === true });
  }

  if (Array.isArray(builtIn)) builtIn.forEach((station) => add(station, true));
  stations.forEach((station) => { if (!incoming.has(station?.id)) add(station, false); });
  for (const station of incoming.values()) {
    if (station.gold) station.cover = await privateCover(station.cover);
  }
  return { stations: [...incoming.values()], libraryVersion };
}

export function watchStationCatalogue(refresh) {
  let running = false;
  async function check() {
    if (document.hidden || running) return;
    running = true;
    try {
      await refresh();
    } catch {
      // Keep playing and retry on the next catalogue update.
    } finally {
      running = false;
    }
  }
  setInterval(check, refreshInterval);
  document.addEventListener("visibilitychange", check);
}

export function createStationAnnouncement(tuneStation, canShow) {
  const panel = document.getElementById("station-announcement");
  const cover = document.getElementById("announcement-cover");
  const section = document.getElementById("announcement-section");
  const title = document.getElementById("announcement-title");
  const tune = document.getElementById("announcement-tune");
  const close = document.getElementById("announcement-close");
  const pending = [];
  let current;

  function showNext() {
    if (current || !canShow()) return;
    current = pending.shift();
    if (!current) return;
    cover.src = current.cover;
    panel.toggleAttribute("data-gold", Boolean(current.gold));
    section.textContent = `${current.gold ? "Emisora desbloqueada" : "Nueva emisora"} · ${current.section}`;
    renderStationName(title, current.name, current.id);
    panel.showModal();
    tune.focus({ preventScroll: true });
  }

  function dismiss(shouldTune = false) {
    const station = current;
    current = undefined;
    panel.close();
    if (shouldTune) tuneStation(station);
    showNext();
  }

  close.addEventListener("click", () => dismiss());
  tune.addEventListener("click", () => dismiss(true));
  panel.addEventListener("cancel", (event) => {
    event.preventDefault();
    dismiss();
  });

  return {
    show(station) {
      pending.push(station);
      showNext();
    },
    showNext,
    isOpen: () => panel.open,
    handleAction(action, direction) {
      if (action === "exitMenu") close.click();
      else if (action === "confirm" || action === "cross") {
        (document.activeElement === close ? close : tune).click();
      } else if (direction) {
        (direction < 0 ? tune : close).focus({ preventScroll: true });
      }
      return true;
    },
  };
}
