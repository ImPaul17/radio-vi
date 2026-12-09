import { serviceFetch } from "./media-access.js";
import { mediaUrl } from "./media-url.js";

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
  const pending = [];
  let current;
  let timer;

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (panel.matches(":focus-within, :hover")) schedule();
      else advance();
    }, 14000);
  }

  function advance() {
    clearTimeout(timer);
    current = pending.shift();
    panel.hidden = !current;
    if (!current) return;
    cover.src = current.cover;
    section.textContent = `Nueva emisora · ${current.section}`;
    title.textContent = current.name;
    schedule();
  }

  document.getElementById("announcement-close").addEventListener("click", advance);
  document.getElementById("announcement-tune").addEventListener("click", () => {
    if (current) tuneStation(current);
    advance();
  });
  return (station) => {
    pending.push(station);
    if (!current) advance();
  };
}
