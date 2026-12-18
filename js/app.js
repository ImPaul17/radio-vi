import { demandShelf, extraRadioShelf, radioShelf } from "./covers.js";
import { bindSwipe, wireControls } from "./controls.js";
import { createRadioPlayer } from "./player.js";
import { mediaUrl } from "./media-url.js";
import { createPlaybackBar } from "./playback-bar.js";
import { createVolumeControl } from "./volume.js";
import { createSettingsControl } from "./settings.js";
import { createControllerPairing } from "./controller-pairing.js";
import { radioFontReady } from "./radio-font.js";
import { session, changePin, finishLoading, logout, redeemPromotion, saveStations, verifyPin } from "./auth.js";
import { createAccountPanel } from "./account.js";
import { createPromotionPanel } from "./promotion.js";
import { createMyStationsEditor } from "./my-stations.js";
import { setPinSoundsEnabled } from "./pin-sounds.js";
import { createStationAnnouncement, fetchStationCatalogue, watchStationCatalogue } from "./managed-stations.js";
import { renderStationName } from "./station-name.js";
import { createListeningState } from "./listening-state.js";

const $ = (id) => document.getElementById(id);
const allStations = [
  ...extraRadioShelf.map((station) => ({ ...station, mode: station.section, section: "Extra Radio" })),
  ...radioShelf.map((station) => ({ ...station, mode: station.section, section: "Radio" })),
  ...demandShelf.map((station) => ({ ...station, mode: station.section, section: "Bajo Demanda" })),
];
const catalogById = new Map(allStations.map((station) => [station.id, station]));
const shelves = { my: personalShelf(session.stations), extra: [...extraRadioShelf], radio: [...radioShelf], demand: [...demandShelf] };
const modes = Object.keys(shelves);
const positions = { my: 0, extra: 0, radio: 0, demand: 0 };
const listening = createListeningState(session.username);
const emptyPersonalShelf = { id: "my-stations-empty", name: "Mis emisoras" };
const cardOffsets = [-2, -1, 0, 1, 2];
const photos = ["coast", "marsh", "city", "harbor", "road", "club"];
const scenes = [...document.querySelectorAll(".scene-photo")];
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const cards = $("cards");
const radioControls = [cards.closest("main"), $("playback-dock")];
const unavailableNotice = $("radio-unavailable");
const coverImages = new Map();
const maxCoverWait = 6000;
const dial = $("dial");
const modeControl = $("mode-control");
const modeButtons = new Map(modes.map((section) => [section, $(`${section}-mode`)]));
const stationAudio = $("station-audio");
const tuneAudio = $("tune-audio");
const powerAudio = $("power-audio");
powerAudio.src = mediaUrl("media/radio-local/power.wav");
const keyButtons = {
  previous: $("shoulder-left"), next: $("shoulder-right"), togglePower: $("power"),
  previousTrack: $("song-previous"), nextTrack: $("song-next"), togglePlaylist: $("playlist-toggle"),
  toggleVolume: $("volume-toggle"), volumeSelect: $("volume-select"), exitMenu: $("menu-exit"),
  toggleSettings: $("settings-toggle"), settingsSelect: $("settings-select"),
  playlistSelect: $("playlist-select"),
};

let mode = "radio";
let radioOff = true;
let sceneIndex = 0;
let sceneSource = "";
let nowPlaying;
let tuningAnimation;

const player = createRadioPlayer({
  audio: stationAudio,
  tune: tuneAudio,
  stationIds: [...radioShelf, ...extraRadioShelf, ...demandShelf].map(({ id }) => id),
  savedPositions: listening.savedPositions,
  onPositionChange: listening.remember,
  onChange(track) {
    nowPlaying = track;
    renderInfo();
  },
  onUpdate: renderPlayback,
});

const playbackBar = createPlaybackBar({
  onChoose: (index) => playFromBar((id) => player.playQueueEntry(id, index)),
  onStep(direction) {
    player.playTune();
    playFromBar((id) => player.stepQueue(id, direction));
  },
  onToggle(open) {
    if (open) {
      volumeControl.close();
      const selectedTrack = $("playlist-entries").querySelector("[data-selected]");
      (selectedTrack ?? $("menu-exit")).focus({ preventScroll: true });
    }
    playPowerSound();
  },
  onSeek(seconds) {
    const station = currentStation();
    if (!radioOff && station) player.seek(station.id, seconds);
  },
});

const volumeControl = createVolumeControl({
  music: stationAudio,
  onToggle(open) {
    if (open) playbackBar.close();
    playPowerSound();
  },
  onSelect: playPowerSound,
});

const controllerPairing = createControllerPairing({
  relay: mediaUrl(""),
  accountPairing: !document.documentElement.hasAttribute("data-mobile-radio"),
  getScene: () => sceneSource,
  onPress: playPowerSound,
  onViewChange(open) {
    settingsControl.showController(open);
    if ($("settings-dialog").open) {
      if (open) $("controller-back").focus({ preventScroll: true });
      playPowerSound();
    }
  },
  onPaired() {
    if (controllerPairing.isOpen() && settingsControl.isOpen()) settingsControl.close();
  },
});

const settingsControl = createSettingsControl({
  onOpen() {
    volumeControl.close();
    playbackBar.close();
    playPowerSound();
  },
  onClose() {
    controllerPairing.closeView();
    playPowerSound();
    announcements.showNext();
  },
  onMove: () => player.playTune(),
  onSelect: playPowerSound,
  onShuffleChange: player.setShuffle,
  onController: controllerPairing.open,
  onAccount: () => accountPanel.open(),
  onPromotion: () => promotionPanel.open(),
  onBack() {
    const subview = activeSettingsSubview();
    if (subview) {
      subview.close();
      return true;
    }
    return controllerPairing.closeView();
  },
  onEffectsChange(enabled) {
    setPinSoundsEnabled(enabled);
    for (const effect of [tuneAudio, powerAudio]) {
      effect.muted = !enabled;
      if (effect.muted) effect.pause();
    }
  },
});

const promotionPanel = createPromotionPanel({
  onViewChange(open) {
    settingsControl.showPromotion(open);
    playPowerSound();
  },
  onMove: () => player.playTune(),
  onSelect: playPowerSound,
  onRedeem: redeemPromotion,
  onUnlock() {
    settingsControl.close();
    void updateStationCatalogue(true).catch(() => {
      // The periodic catalogue check will pick up the unlock on its next pass.
    });
  },
});

const accountPanel = createAccountPanel({
  getUsername: () => session.username,
  onVerifyPin: verifyPin,
  onChangePin: changePin,
  onEditStations: () => myStationsEditor.open(),
  onLogout: logout,
  onMove: () => player.playTune(),
  onSelect: playPowerSound,
  onViewChange(open) {
    settingsControl.showAccount(open);
    playPowerSound();
  },
});

const myStationsEditor = createMyStationsEditor({
  stations: allStations,
  getSelected: () => shelves.my.map(({ id }) => id),
  onViewChange(open) {
    settingsControl.showStationEditor(open);
    accountPanel.showStationsEditor(open);
    playPowerSound();
  },
  async onSave(ids) {
    const selected = shelves.my[positions.my]?.id;
    shelves.my = personalShelf(await saveStations(ids));
    const newIndex = shelves.my.findIndex(({ id }) => id === selected);
    positions.my = newIndex >= 0 ? newIndex : Math.max(0, Math.min(positions.my, shelves.my.length - 1));
    rememberTuning("my");
    if (mode === "my" && selected !== currentStation()?.id) {
      nowPlaying = undefined;
      if (!radioOff) playSelectedStation();
    }
    render();
  },
});

const announcements = createStationAnnouncement((station) => {
  if (settingsControl.isOpen()) settingsControl.close();
  volumeControl.close();
  playbackBar.close();
  const previous = currentStation()?.id;
  mode = station.mode;
  positions[mode] = shelves[mode].findIndex(({ id }) => id === station.id);
  rememberTuning();
  if (previous !== station.id) {
    nowPlaying = undefined;
    if (!radioOff) playSelectedStation();
    player.playTune();
  }
  render();
  cards.querySelector('[aria-current="true"]')?.focus({ preventScroll: true });
}, () => !settingsControl.isOpen());

let lastLibraryVersion;
let catalogueRefresh = Promise.resolve();

function updateStationCatalogue(live = false) {
  const pending = catalogueRefresh.then(() => refreshStationCatalogue(live));
  catalogueRefresh = pending.catch(() => {});
  return pending;
}

async function refreshStationCatalogue(live) {
  const { stations, libraryVersion } = await fetchStationCatalogue();
  if (live && (libraryVersion !== lastLibraryVersion || stations.some(({ id }) => !catalogById.has(id)))) {
    if (!await player.refreshLibrary()) return;
    lastLibraryVersion = libraryVersion;
  }
  const added = stations.filter(({ id }) => !catalogById.has(id));
  if (!added.length) return;
  const tunedByMode = modes.map((name) => [name, shelves[name][positions[name]]?.id]);
  const order = new Map(stations.map(({ id }, index) => [id, index]));
  for (const station of added) {
    catalogById.set(station.id, station);
    allStations.push(station);
    shelves[station.mode].push(station);
  }
  shelves.my = personalShelf(session.stations);
  for (const [name, id] of tunedByMode) {
    if (name !== "my") shelves[name].sort((a, b) => (order.get(a.id) ?? -1) - (order.get(b.id) ?? -1));
    const tuned = shelves[name].findIndex((station) => station.id === id);
    if (tuned >= 0) positions[name] = tuned;
  }
  myStationsEditor.addStations(added);
  if (live) {
    for (const station of added) {
      void loadCover(station);
      showNewStation(station);
    }
    render();
  }
}

function showNewStation(station) {
  const key = `radio-vi-announcement:${session.username}:${station.id}`;
  try {
    if (localStorage.getItem(key)) return;
    localStorage.setItem(key, "seen");
  } catch {
    // The announcement can still be shown for the current visit.
  }
  announcements.show(station);
}

function activeSettingsSubview() {
  if (promotionPanel.isOpen()) return promotionPanel;
  if (accountPanel.isOpen()) return accountPanel;
  if (myStationsEditor.isOpen()) return myStationsEditor;
  return null;
}

function personalShelf(ids) {
  return [...new Set(ids)].map((id) => catalogById.get(id)).filter(Boolean);
}

function currentShelf() {
  return shelves[mode];
}

function currentStation() {
  return currentShelf()[positions[mode]];
}

function restoreTuning() {
  for (const section of modes) {
    const selected = shelves[section].findIndex(({ id }) => id === listening.savedStations[section]);
    if (selected >= 0) positions[section] = selected;
  }
  if (modes.includes(listening.savedMode)) mode = listening.savedMode;
}

function rememberTuning(section = mode) {
  listening.tune(mode, section, shelves[section][positions[section]]?.id);
}

function flushListeningPosition() {
  player.rememberPosition();
  listening.flush();
}

function playSelectedStation() {
  const station = currentStation();
  if (station) player.playStation(station.id);
  else player.pause();
}

function playFromBar(action) {
  const station = currentStation();
  if (!station) return;
  const wasOff = radioOff;
  radioOff = false;
  action(station.id);
  if (wasOff) render();
}

function renderPlayback() {
  const station = currentStation() ?? emptyPersonalShelf;
  playbackBar.update({ station, state: player.getPlayback(station.id), off: radioOff });
}

function stationIndex(index) {
  const { length } = currentShelf();
  const loops = mode === "radio" || ((mode === "extra" || mode === "my") && length >= 6);
  if (!loops || !length) return index;
  return ((index % length) + length) % length;
}

function changeScene(station) {
  const source = photos[station.scene];
  if (source === sceneSource) return;
  const previous = scenes[sceneIndex];
  if (sceneSource) sceneIndex = 1 - sceneIndex;
  sceneSource = source;
  const next = scenes[sceneIndex];
  next.style.backgroundImage = "url('assets/" + source + ".webp')";
  next.classList.add("visible");
  if (previous !== next) previous.classList.remove("visible");
}

async function loadCover(station) {
  const image = new Image();
  image.alt = "";
  image.draggable = false;
  image.src = new URL(station.cover, new URL("../", import.meta.url));

  try {
    await image.decode();
  } catch {
    return;
  }

  coverImages.set(station.id, image);
  cards.querySelector(`[data-station="${station.id}"] .placeholder`)?.replaceWith(image);
}

async function preloadCovers() {
  let timeout;
  await Promise.race([
    Promise.all(allStations.map(loadCover)),
    new Promise((resolve) => { timeout = setTimeout(resolve, maxCoverWait); }),
  ]);
  clearTimeout(timeout);
}

function stationCard(station, index, offset) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "card";
  button.dataset.station = station.id;
  button.toggleAttribute("data-gold", Boolean(station.gold));
  button.setAttribute("aria-label", station.name);
  button.title = station.name;
  if (offset === 0) button.setAttribute("aria-current", "true");

  const image = coverImages.get(station.id);
  if (image) {
    button.append(image);
  } else {
    const placeholder = document.createElement("span");
    placeholder.className = "placeholder";
    placeholder.textContent = station.monogram;
    placeholder.setAttribute("aria-hidden", "true");
    button.append(placeholder);
  }

  button.addEventListener("click", () => select(index, Math.sign(offset)));
  return button;
}

function emptyStationCard(offset) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "card card-empty";
  button.tabIndex = -1;
  button.setAttribute("aria-label", "Espacio de emisora vacío");
  button.addEventListener("click", () => rejectTuning(Math.sign(offset)));
  return button;
}

function renderCards(direction) {
  tuningAnimation?.cancel();
  const focusWasInCards = cards.contains(document.activeElement);
  const previous = new Map([...cards.querySelectorAll("[data-station]")]
    .map((card) => [card.dataset.station, card.getBoundingClientRect()]));
  const selected = positions[mode];
  const visible = cardOffsets.map((offset) => {
    const index = stationIndex(selected + offset);
    const station = currentShelf()[index];
    return station ? stationCard(station, index, offset) : emptyStationCard(offset);
  });
  cards.replaceChildren(...visible);
  if (focusWasInCards) {
    const target = currentStation() ? visible[Math.floor(visible.length / 2)] : modeButtons.get(mode);
    target.focus({ preventScroll: true });
  }

  if (!direction || reducedMotion.matches) return;
  for (const card of visible) {
    if (!card.offsetWidth) continue;
    const before = previous.get(card.dataset.station);
    const offset = before?.width ? before.left - card.getBoundingClientRect().left : direction * 24;
    card.animate(
      [{ transform: "translateX(" + offset + "px)", opacity: before?.width ? 1 : 0 },
       { transform: "translateX(0)", opacity: 1 }],
      { duration: 220, easing: "cubic-bezier(.2,.7,.26,1)" },
    );
  }
}

function renderInfo() {
  const station = currentStation();
  const artist = $("station-artist");
  renderStationName($("station-name"), station?.name ?? emptyPersonalShelf.name, station?.id);
  $("station-name").toggleAttribute("data-gold", Boolean(station?.gold));
  $("station-track").textContent = station ? (radioOff ? "Apagada" : nowPlaying?.title ?? station.track ?? "") : "Añade emisoras desde Ajustes";
  artist.textContent = !station || radioOff ? "" : nowPlaying?.artist ?? station.artist ?? "";
  artist.title = station && !radioOff && nowPlaying?.writers ? `Composición · ${nowPlaying.writers}` : "";
}

function renderModeGuide() {
  const visible = mode === "my" || mode === "extra" ? modes.slice(0, 3) : modes.slice(1);
  const focused = document.activeElement;
  modeControl.style.setProperty("--guide-index", visible.indexOf(mode));
  for (const [section, button] of modeButtons) {
    const wasHidden = button.hidden;
    button.hidden = !visible.includes(section);
    button.setAttribute("aria-pressed", String(mode === section));
    if (wasHidden && !button.hidden && !reducedMotion.matches) {
      button.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 185 });
    }
  }
  if (modeControl.contains(focused) && focused.hidden) modeButtons.get(mode).focus({ preventScroll: true });
}

function render(direction = 0) {
  const canTune = currentShelf().length > 1;
  const station = currentStation();
  renderModeGuide();
  renderInfo();
  $("power-label").textContent = radioOff ? "Encender" : "Apagar";
  $("power").disabled = !station && radioOff;
  document.body.dataset.radioMode = mode;
  document.body.toggleAttribute("data-off", radioOff);
  dial.disabled = !canTune;
  dial.max = canTune ? currentShelf().length : cardOffsets.length;
  dial.value = canTune ? positions[mode] + 1 : cardOffsets.indexOf(0) + 1;
  dial.setAttribute("aria-valuetext", canTune ? station.name + ", " + dial.value + " de " + dial.max : station?.name ?? emptyPersonalShelf.name);
  renderCards(direction);
  renderPlayback();
  if (station?.scene != null) changeScene(station);
}

function select(index, direction = Math.sign(index - positions[mode])) {
  const selected = stationIndex(index);
  if (!currentShelf()[selected]) {
    rejectTuning(direction);
    return;
  }
  if (selected === positions[mode]) {
    if (!radioOff) playSelectedStation();
    return;
  }

  positions[mode] = selected;
  rememberTuning();
  nowPlaying = undefined;
  if (!radioOff) {
    player.playTune();
    playSelectedStation();
  }
  render(direction);
}

function step(direction) {
  select(positions[mode] + direction, direction);
}

function rejectTuning(direction) {
  player.playTune();
  if (reducedMotion.matches) return;
  tuningAnimation?.cancel();
  tuningAnimation = cards.animate([
    { transform: "translateX(0)" },
    { transform: `translateX(${-direction * 8}px)`, offset: .35 },
    { transform: "translateX(0)" },
  ], { duration: 180, easing: "ease-out" });
}

function setMode(nextMode) {
  if (mode === nextMode) return;
  const previousStation = currentStation()?.id;
  const direction = modes.indexOf(nextMode) - modes.indexOf(mode);
  mode = nextMode;
  rememberTuning();
  if (currentStation()?.id !== previousStation) {
    nowPlaying = undefined;
    if (radioOff) player.pause();
    else playSelectedStation();
  }
  player.playTune();
  render(Math.sign(direction));
}

function moveMode(direction) {
  const nextMode = modes[modes.indexOf(mode) + direction];
  if (nextMode) setMode(nextMode);
}

function playPowerSound() {
  if (powerAudio.muted) return;
  powerAudio.currentTime = 0;
  powerAudio.play().catch(() => {});
}

function exitMenu() {
  const wasVolume = volumeControl.close();
  if (!wasVolume && !playbackBar.close()) return;
  $(wasVolume ? "volume-toggle" : "playlist-toggle").focus({ preventScroll: true });
  playPowerSound();
}

function togglePower() {
  if (radioOff && !currentStation()) return;
  radioOff = !radioOff;
  if (radioOff) player.pause();
  else playSelectedStation();
  playPowerSound();
  render();
}

function animateControlPress(action) {
  const button = keyButtons[action];
  if (!button || button.disabled || reducedMotion.matches) return;

  button.firstElementChild.animate([
    { transform: "none" },
    { transform: "var(--button-pressed)", offset: .44 },
    { transform: "none" },
  ], { duration: 240, easing: "ease-out" });
}

bindSwipe(cards, (x, y) => {
  if (Math.abs(y) > Math.abs(x)) moveMode(Math.sign(y));
  else step(x < 0 ? 1 : -1);
});

bindSwipe(modeControl, (x, y) => {
  if (Math.abs(y) >= 24 && Math.abs(y) >= Math.abs(x)) moveMode(Math.sign(y));
}, (distance) => {
  if (distance === null) {
    modeControl.style.removeProperty("--drag-offset");
    modeControl.classList.remove("dragging");
    return;
  }
  modeControl.style.setProperty("--drag-offset", distance + "px");
  modeControl.classList.add("dragging");
});

let lastModeWheel = -Infinity;
modeControl.addEventListener("wheel", (event) => {
  if (!event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY) || event.ctrlKey) return;
  event.preventDefault();
  const now = performance.now();
  if (now - lastModeWheel < 180) return;
  lastModeWheel = now;
  moveMode(Math.sign(event.deltaY));
}, { passive: false });

for (const id of ["previous", "shoulder-left"]) $(id).addEventListener("click", () => step(-1));
for (const id of ["next", "shoulder-right"]) $(id).addEventListener("click", () => step(1));
for (const [section, button] of modeButtons) button.addEventListener("click", () => setMode(section));
$("power").addEventListener("click", togglePower);
$("menu-exit").addEventListener("click", exitMenu);
dial.addEventListener("input", () => select(dial.valueAsNumber - 1));

const navigationActions = {
  left: { radio: "previous", playlist: -1, volume: -5 },
  right: { radio: "next", playlist: 1, volume: 5 },
  up: { radio: "modeUp", playlist: -1, volume: 5 },
  down: { radio: "modeDown", playlist: 1, volume: -5 },
  leftStickUpRight: { radio: "next", playlist: -1, volume: 1 },
  leftStickDownLeft: { radio: "previous", playlist: 1, volume: -1 },
};

const radioActions = {
  previous: () => step(-1),
  next: () => step(1),
  modeUp: () => moveMode(-1),
  modeDown: () => moveMode(1),
  previousTrack: () => $("song-previous").click(),
  nextTrack: () => $("song-next").click(),
  togglePlaylist: () => $("playlist-toggle").click(),
  toggleVolume: () => $("volume-toggle").click(),
  toggleSettings: () => $("settings-toggle").click(),
  togglePower,
  exitMenu,
};

wireControls({
  isActive: () => !radioControls[0].inert,
  getRemoteGamepad: controllerPairing.nextGamepad,
  subscribeRemoteGamepad: controllerPairing.subscribeGamepad,
  gridNavigation: (context) => context.startsWith("account-pin-"),
  getContext() {
    if (announcements.isOpen()) return "announcement";
    if (promotionPanel.isOpen()) return "promotion";
    if (accountPanel.isOpen()) return accountPanel.getKeypadContext() ?? "account";
    if (myStationsEditor.isOpen()) return "my-stations";
    if (settingsControl.isOpen() && controllerPairing.isOpen()) return "controller-pairing";
    if (settingsControl.isOpen()) return "settings";
    if (volumeControl.isOpen()) return volumeControl.isAdjusting() ? "volume-adjust" : "volume";
    return playbackBar.isOpen() ? "playlist" : "radio";
  },
  onAction(action, source) {
    if (source !== "keyboard" && accountPanel.getKeypadContext()) {
      accountPanel.handleKeypadAction(action);
      return true;
    }
    const navigation = navigationActions[action];
    const rightStickVertical = action === "modeUp" ? -1 : action === "modeDown" ? 1 : 0;
    const menuDirection = navigation?.playlist ?? rightStickVertical;
    if (announcements.isOpen()) return announcements.handleAction(action, menuDirection);
    const subview = activeSettingsSubview();
    if (subview) {
      if (source === "keyboard") return false;
      if (action === "exitMenu" || action === "toggleSettings") subview.close();
      else if (menuDirection) subview.moveFocus(menuDirection);
      else if (action === "confirm" || action === "cross") subview.activateFocus();
      return true;
    }
    if (settingsControl.isOpen()) {
      if (controllerPairing.isOpen()) {
        if (action === "exitMenu" || action === "toggleSettings") settingsControl.back();
        else if (action === "confirm" || action === "cross") controllerPairing.activateFocus();
        return true;
      }
      if (action === "exitMenu" || action === "toggleSettings") settingsControl.close();
      else if (menuDirection) settingsControl.moveSelection(menuDirection);
      else if (action === "confirm" || action === "cross") {
        animateControlPress("settingsSelect");
        settingsControl.confirm();
      }
      return true;
    }
    const volumeOpen = volumeControl.isOpen();
    const playlistOpen = playbackBar.isOpen();
    const menuOpen = volumeOpen || playlistOpen;
    if (menuOpen && (action === "togglePlaylist" || action === "toggleVolume")) return true;
    if (!menuOpen && action === "exitMenu") return false;
    if (volumeOpen && action !== "exitMenu" && action !== "toggleSettings") {
      if (navigation) {
        if (volumeControl.isAdjusting()) volumeControl.adjust(navigation.volume);
      } else if (action === "confirm" || action === "cross") {
        animateControlPress("volumeSelect");
        volumeControl.confirm();
      }
      return true;
    }
    if (playlistOpen) {
      const direction = navigation?.playlist;
      if (direction) {
        playbackBar.moveSelection(direction, { focus: source === "keyboard" });
        return true;
      }
      if (action === "confirm" || action === "cross") {
        animateControlPress("playlistSelect");
        playbackBar.playSelection();
        return true;
      }
    }
    const radioAction = navigation?.radio ?? (action === "cross" ? "togglePower" : action);
    const run = radioActions[radioAction];
    if (!run) return false;
    animateControlPress(radioAction);
    run();
    return true;
  },
});

const initialCatalogue = updateStationCatalogue().catch(() => {});
Promise.all([initialCatalogue.then(preloadCovers), player.ready]).then(async ([, available]) => {
  restoreTuning();
  render();
  document.body.toggleAttribute("data-radio-unavailable", !available);
  unavailableNotice.hidden = available;
  if (!available) showNoticeLettering();
  await finishLoading(available);
  if (available) {
    for (const control of radioControls) control.inert = false;
    controllerPairing.listenForAccount();
    allStations.filter(({ announce }) => announce).forEach(showNewStation);
  }
  watchStationCatalogue(() => updateStationCatalogue(true));
});

window.addEventListener("pagehide", flushListeningPosition);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) flushListeningPosition();
});
window.addEventListener("pageshow", ({ persisted }) => {
  if (!persisted || radioOff) return;
  radioOff = true;
  nowPlaying = undefined;
  player.pause();
  render();
});

function showNoticeLettering() {
  const image = unavailableNotice.querySelector("img");
  image.src = image.dataset.src;
  image.decode().then(() => {
    unavailableNotice.classList.add("has-lettering");
    image.hidden = false;
  }, () => {});
  radioFontReady.then((available) => unavailableNotice.classList.toggle("has-radio-font", available));
}
