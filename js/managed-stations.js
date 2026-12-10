import { serviceFetch } from "./media-access.js";
import { mediaUrl } from "./media-url.js";
import { renderStationName } from "./station-name.js";

const labels = new Map([["extra", "Extra Radio"], ["radio", "Radio"], ["demand", "Bajo Demanda"]]);
const refreshInterval = 4000;

export async function fetchManagedStations() {
  const response = await serviceFetch(mediaUrl("api/catalog"), { cache: "no-store", signal: AbortSignal.timeout(6000) });
  if (!response.ok) throw new Error("Catálogo no disponible");
  const { stations } = await response.json();
  if (!Array.isArray(stations)) throw new Error("Catálogo no válido");
  return stations.flatMap((record) => {
    const { id, title, section, cover } = record ?? {};
    if (typeof id !== "string" || !/^managed-[a-z0-9-]{1,40}$/.test(id) || typeof title !== "string" ||
        !title.trim() || !labels.has(section) || typeof cover !== "string" || !/^\d+-[a-z0-9-]+\.webp$/.test(cover)) return [];
    return [{ id, name: title, mode: section, section: labels.get(section), scene: 2,
      cover: mediaUrl(`assets/covers/${cover}`).href, monogram: title.trim().slice(0, 2).toUpperCase() }];
  });
}

export function watchManagedStations(refresh) {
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

export function createStationAnnouncement(tuneStation) {
  const panel = document.getElementById("station-announcement");
  const cover = document.getElementById("announcement-cover");
  const section = document.getElementById("announcement-section");
  const title = document.getElementById("announcement-title");
  const tune = document.getElementById("announcement-tune");
  const close = document.getElementById("announcement-close");
  const pending = [];
  let current;

  function showNext() {
    current = pending.shift();
    if (!current) return;
    cover.src = current.cover;
    section.textContent = `Nueva emisora · ${current.section}`;
    renderStationName(title, current.name, current.id);
    panel.showModal();
    tune.focus({ preventScroll: true });
  }

  function dismiss(shouldTune = false) {
    const station = current;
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
      if (!current) showNext();
    },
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
