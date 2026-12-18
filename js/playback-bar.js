import { bindSwipe } from "./controls.js";
import { renderStationName } from "./station-name.js";

const premiereDate = new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "long", timeZone: "UTC" });
const providerLabels = new Map([
  ["https://open.spotify.com", "Spotify"],
  ["https://www.youtube.com", "YouTube"],
  ["https://youtube.com", "YouTube"],
  ["https://music.youtube.com", "YouTube"],
  ["https://youtu.be", "YouTube"],
]);

function providerLink(entry) {
  if (!entry?.scheduled || typeof entry.externalUrl !== "string") return null;
  try {
    const url = new URL(entry.externalUrl);
    const provider = providerLabels.get(url.origin);
    return provider && !url.username && !url.password ? { url, label: `Abrir en ${provider}` } : null;
  } catch {
    return null;
  }
}

function scheduledLabel(entry) {
  const date = new Date(entry.premiere);
  return Number.isNaN(date.getTime()) ? "Próximamente" : `Próximamente · ${premiereDate.format(date)}`;
}

function timeLabel(value) {
  const seconds = Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0;
  return String(Math.floor(seconds / 60)).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0");
}

function trackRow(entry, index, heading, grouped) {
  const row = document.createElement("li");
  const provider = providerLink(entry);
  if (heading) {
    row.setAttribute("data-group-start", "");
    const label = document.createElement("h3");
    label.className = "playlist-group-heading";
    label.textContent = heading;
    row.append(label);
  }
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.index = index;
  const info = document.createElement("span");
  const title = document.createElement("strong");
  title.textContent = entry.title;
  info.append(title);
  if (entry.scheduled && !provider) {
    button.setAttribute("aria-disabled", "true");
    title.title = entry.title;
    const status = document.createElement("span");
    const time = document.createElement("time");
    time.dateTime = entry.premiere;
    time.textContent = scheduledLabel(entry);
    status.append(time);
    info.append(status);
    button.append(info);
    row.append(button);
    return row;
  }
  const credits = [entry.artist, grouped ? "" : entry.album].filter(Boolean).join(" · ");
  if (credits) {
    const attribution = document.createElement("span");
    attribution.textContent = credits;
    if (entry.album) attribution.title = credits;
    info.append(attribution);
  }
  const time = document.createElement("span");
  time.className = "song-time";
  time.textContent = provider?.label ?? timeLabel(entry.trackId === undefined ? entry.durationMs / 1000 : entry.start);
  if (provider) button.setAttribute("aria-label", `${entry.title} · ${provider.label}`);
  button.append(info, time);
  row.append(button);
  return row;
}

function trackStop(entry, index, heading) {
  const stop = document.createElement("button");
  stop.type = "button";
  stop.className = "playlist-stop";
  stop.dataset.index = index;
  stop.toggleAttribute("data-group-start", Boolean(heading));
  stop.tabIndex = -1;
  const label = entry.scheduled ? `${entry.title} · ${providerLink(entry)?.label ?? scheduledLabel(entry)}` : entry.title;
  stop.setAttribute("aria-label", `Seleccionar ${label}`);
  return stop;
}

const maxVisibleRows = 5;
const wheelDelay = 150;

export function createPlaybackBar({ onChoose, onStep, onSeek, onToggle }) {
  const $ = (id) => document.getElementById(id);
  const list = $("playlist-entries");
  const stops = $("playlist-stops");
  const panel = $("playlist-panel");
  const header = panel.querySelector(".playback-panel-header");
  const playlistName = $("playlist-name");
  const mobile = document.documentElement.hasAttribute("data-mobile-radio");
  const playlistWindow = $("playlist-window");
  const playlistStick = playlistWindow.querySelector(".playlist-stick");
  const selectButton = $("playlist-select");
  const toggle = $("playlist-toggle");
  const slider = $("song-progress");
  const elapsed = $("song-elapsed");
  let current;
  let queue = [];
  let playlistStation;
  let stationName = playlistName.textContent;
  let active = -1;
  let selected = -1;
  let firstVisible = 0;
  let windowRows = maxVisibleRows;
  let renderedFirst = -1;
  let renderedRows = -1;
  let lastWheelTime = -Infinity;
  let lastWheelDirection = 0;
  let scrubKey = "";

  function groupHeading(index, first) {
    const album = queue[index].album;
    return album && (index === first || album !== queue[index - 1].album) ? album : "";
  }

  function renderWindow({ rebuild = false, focus = false } = {}) {
    const hadRowFocus = list.contains(document.activeElement);
    const visibleRows = Math.min(queue.length, windowRows);
    const grouped = playlistStation === "fu-soundz";
    if (rebuild || renderedFirst !== firstVisible || renderedRows !== visibleRows) {
      const tracks = queue.slice(firstVisible, firstVisible + visibleRows);
      const headings = tracks.map((_, row) => grouped ? groupHeading(firstVisible + row, firstVisible) : "");
      list.replaceChildren(...tracks.map((track, row) => trackRow(track, firstVisible + row, headings[row], grouped)));
      stops.replaceChildren(...tracks.map((track, row) => trackStop(track, firstVisible + row, headings[row])));
      playlistWindow.toggleAttribute("data-event-groups", grouped);
      renderedFirst = firstVisible;
      renderedRows = visibleRows;
    }

    let headings = 0;
    let selectedHeadings = 0;
    for (const [row, entry] of [...list.children].entries()) {
      const button = entry.lastElementChild;
      const index = firstVisible + row;
      const isSelected = index === selected;
      if (entry.hasAttribute("data-group-start")) headings++;
      if (isSelected) selectedHeadings = headings;
      button.toggleAttribute("data-selected", isSelected);
      button.tabIndex = isSelected ? 0 : -1;
      stops.children[row].setAttribute("aria-pressed", String(isSelected));
      if (index === active) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    }

    playlistWindow.toggleAttribute("data-empty", !visibleRows);
    playlistWindow.style.setProperty("--playlist-last-row", String(Math.max(0, visibleRows - 1)));
    playlistWindow.style.setProperty("--playlist-selected-row", String(Math.max(0, selected - firstVisible)));
    if (grouped) {
      const leading = Number(list.firstElementChild?.hasAttribute("data-group-start") ?? false);
      playlistWindow.style.setProperty("--playlist-leading-group", String(leading));
      playlistWindow.style.setProperty("--playlist-last-groups", String(headings - leading));
      playlistWindow.style.setProperty("--playlist-selected-groups", String(Math.max(0, selectedHeadings - leading)));
    }
    const chosen = queue[selected];
    const provider = providerLink(chosen);
    const heading = grouped && chosen?.album ? `${stationName} · ${chosen.album}` : stationName;
    renderStationName(playlistName, heading, playlistStation);
    selectButton.disabled = !chosen || (chosen.scheduled && !provider);
    if (chosen) {
      const label = chosen.scheduled ? provider?.label ?? scheduledLabel(chosen) : `Reproducir ${chosen.title}`;
      selectButton.setAttribute("aria-label", label);
    }
    if (focus || hadRowFocus) {
      const target = list.children[selected - firstVisible]?.lastElementChild ?? toggle;
      if (target !== document.activeElement) target.focus({ preventScroll: true });
    }
  }

  function centerSelection() {
    firstVisible = Math.min(Math.max(0, selected - Math.floor(windowRows / 2)), Math.max(0, queue.length - windowRows));
  }

  function resetSelection(rebuild = false) {
    selected = queue.length ? Math.min(queue.length - 1, Math.max(0, active)) : -1;
    centerSelection();
    renderWindow({ rebuild });
  }

  function fitWindow() {
    if (!mobile || !isOpen()) return;
    const rowHeight = list.firstElementChild?.lastElementChild?.getBoundingClientRect().height;
    if (!rowHeight) return;
    const available = panel.getBoundingClientRect().height - header.getBoundingClientRect().height;
    const headingHeight = list.querySelector(".playlist-group-heading")?.getBoundingClientRect().height ?? 0;
    let rows = Math.max(1, Math.min(maxVisibleRows, Math.floor(available / rowHeight)));
    if (headingHeight) {
      // Reserve enough room for every possible window so crossing an event boundary does not change capacity.
      const fits = (size) => queue.every((_, start) => {
        const end = Math.min(queue.length, start + size);
        let headings = 0;
        for (let index = start; index < end; index++) {
          if (groupHeading(index, start)) headings++;
        }
        return (end - start) * rowHeight + headings * headingHeight <= available + 0.1;
      });
      while (rows > 1 && !fits(rows)) rows--;
    }
    if (windowRows === rows) return;
    windowRows = rows;
    centerSelection();
    renderWindow();
  }

  function isOpen() {
    return !panel.hidden;
  }

  function selectSong(index, { focus = false } = {}) {
    if (!isOpen() || selected < 0) return false;

    const next = Math.min(queue.length - 1, Math.max(0, index));
    if (next === selected) {
      if (focus) renderWindow({ focus: true });
      return false;
    }

    selected = next;
    if (selected < firstVisible) firstVisible = selected;
    if (selected >= firstVisible + windowRows) firstVisible = selected - windowRows + 1;
    renderWindow({ focus });
    return true;
  }

  function moveSelection(direction, options) {
    const step = Math.sign(direction);
    return step ? selectSong(selected + step, options) : false;
  }

  function playSelection() {
    if (!isOpen() || selected < 0) return false;
    const chosen = queue[selected];
    const provider = providerLink(chosen);
    if (provider) {
      window.open(provider.url.href, "_blank", "noopener,noreferrer");
      return true;
    }
    if (chosen.scheduled) return false;
    onChoose(selected);
    return true;
  }

  function showProgress(value) {
    elapsed.textContent = timeLabel(value);
    slider.setAttribute("aria-valuetext", elapsed.textContent + " de " + timeLabel(current.state.duration));
    slider.style.setProperty("--range-position", value / Number(slider.max) * 100 + "%");
  }

  function update({ station, state, off }) {
    const positionKey = station.id + ":" + state.index + ":" + state.start;
    current = { state, positionKey };
    if (playlistStation !== station.id || queue !== state.queue) {
      playlistStation = station.id;
      queue = state.queue;
      active = state.active;
      stationName = station.name;
      playlistName.toggleAttribute("data-gold", Boolean(station.gold));
      $("playlist-count").textContent = queue.length + (queue.length === 1 ? " pista" : " pistas");
      resetSelection(true);
      fitWindow();
    } else if (active !== state.active) {
      active = state.active;
      renderWindow();
    }
    toggle.disabled = !queue.length;
    $("song-previous").disabled = state.playableCount < 2;
    $("song-next").disabled = state.playableCount < 2;
    slider.disabled = off || !state.playing || !state.duration;
    if (scrubKey !== positionKey || slider.disabled) {
      scrubKey = "";
      slider.max = state.duration || 1;
      slider.value = state.elapsed;
      showProgress(state.elapsed);
    }
    $("song-duration").textContent = timeLabel(state.duration);
  }

  function setPlaylistOpen(open) {
    panel.hidden = !open;
    document.body.toggleAttribute("data-playlist-open", open);
    toggle.setAttribute("aria-expanded", String(open));
  }

  function close() {
    if (panel.hidden) return false;
    setPlaylistOpen(false);
    return true;
  }

  toggle.addEventListener("click", () => {
    const closed = close();
    if (!closed) {
      setPlaylistOpen(true);
      lastWheelTime = -Infinity;
      fitWindow();
      resetSelection();
    }
    onToggle?.(!closed);
  });
  $("song-previous").addEventListener("click", () => onStep(-1));
  $("song-next").addEventListener("click", () => onStep(1));
  selectButton.addEventListener("click", playSelection);
  stops.addEventListener("click", (event) => {
    const stop = event.target.closest(".playlist-stop");
    if (stop) selectSong(Number(stop.dataset.index), { focus: true });
  });
  list.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-index]");
    if (!button || !isOpen()) return;
    selectSong(Number(button.dataset.index));
    playSelection();
  });
  panel.addEventListener("wheel", (event) => {
    if (!isOpen() || !event.deltaY || event.ctrlKey) return;
    event.preventDefault();
    const direction = Math.sign(event.deltaY);
    const now = performance.now();
    if (direction === lastWheelDirection && now - lastWheelTime < wheelDelay) return;
    lastWheelDirection = direction;
    lastWheelTime = now;
    moveSelection(direction);
  }, { passive: false });
  bindSwipe(playlistStick, (x, y) => {
    if (Math.abs(y) >= Math.abs(x)) moveSelection(Math.sign(y));
  }, (distance) => {
    if (distance === null || !isOpen()) {
      playlistWindow.style.removeProperty("--playlist-drag-offset");
      playlistWindow.classList.remove("dragging");
      return;
    }
    playlistWindow.style.setProperty("--playlist-drag-offset", `${distance}px`);
    playlistWindow.classList.add("dragging");
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented || !isOpen()) return;
    event.preventDefault();
    close();
    toggle.focus({ preventScroll: true });
  });
  slider.addEventListener("input", () => {
    scrubKey = current.positionKey;
    showProgress(slider.valueAsNumber);
  });
  slider.addEventListener("change", () => {
    if (scrubKey === current.positionKey) onSeek(slider.valueAsNumber);
    scrubKey = "";
  });

  if (mobile) {
    const observer = new ResizeObserver(fitWindow);
    observer.observe(panel);
    observer.observe(header);
  }

  return { update, close, isOpen, moveSelection, playSelection };
}
