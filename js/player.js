import { mediaUrl, usesRemoteMedia } from "./media-url.js";
import { authorizedAudioUrl, serviceFetch } from "./media-access.js";

const mediaDirectory = mediaUrl("media/radio-local/");
const availabilityTimeout = 6000;
const emptyQueues = { entries: [], playable: [] };

function hasAudioSource(track) {
  return typeof track?.src === "string" && Boolean(track.src.trim());
}

function hasPremiere(track) {
  return typeof track?.premiere === "string" && /^\d{4}-\d{2}-\d{2}$/.test(track.premiere) &&
    Number.isFinite(Date.parse(track.premiere));
}

function hasProviderLink(track) {
  return typeof track?.externalUrl === "string" && /^https:\/\/(?:open\.spotify\.com|www\.youtube\.com)\//.test(track.externalUrl);
}

async function loadLibrary() {
  try {
    const response = await serviceFetch(new URL("manifest.json", mediaDirectory), {
      cache: "no-store",
      signal: AbortSignal.timeout(availabilityTimeout),
    });
    if (response.ok) {
      const manifest = await response.json();
      return Object.fromEntries(Object.entries(manifest ?? {}).filter(([, tracks]) => (
        Array.isArray(tracks) && tracks.length && tracks.every((track) => hasAudioSource(track) || hasPremiere(track) || hasProviderLink(track))
      )));
    }
  } catch {
    // The local media directory may be missing on a fresh checkout.
  }
  return null;
}

async function hasAudio(manifest, stationIds = Object.keys(manifest)) {
  const paths = [...new Set([...stationIds, ...Object.keys(manifest)])]
    .map((id) => manifest[id]?.find(hasAudioSource)?.src).filter(Boolean).slice(0, 3);
  const signal = AbortSignal.timeout(availabilityTimeout);
  try {
    await Promise.any(paths.map(async (path) => {
      const response = await fetch(authorizedAudioUrl(new URL(path, mediaDirectory)), {
        cache: "no-store",
        headers: { Range: "bytes=0-63" },
        signal,
      });
      const reader = response.body?.getReader();
      try {
        if (response.ok && response.headers.get("content-type")?.startsWith("audio/")) {
          const sample = await reader?.read();
          if (sample?.value?.byteLength) return;
        }
      } finally {
        reader?.cancel().catch(() => {});
      }
      throw new Error("Audio no disponible");
    }));
    return true;
  } catch {
    return false;
  }
}

function shuffleDeck(length, active = -1) {
  const shuffled = Array.from({ length }, (_, index) => index).filter((index) => index !== active);
  for (let index = shuffled.length - 1; index > 0; index--) {
    const other = Math.floor(Math.random() * (index + 1));
    [shuffled[index], shuffled[other]] = [shuffled[other], shuffled[index]];
  }
  return shuffled;
}

function sourceIndex(playlist, src, index) {
  if (!playlist || !src) return -1;
  return playlist[index]?.src === src ? index : playlist.findIndex((track) => track.src === src);
}

function resumePosition(playlist, position) {
  const index = sourceIndex(playlist, position?.src, position?.index);
  if (index < 0) return;
  const duration = playlist[index].durationMs / 1000;
  const time = duration > 0 && position.time >= duration ? Math.max(0, duration - 0.1) : position.time;
  return { index, time };
}

export function createRadioPlayer({
  audio, tune, stationIds, onChange, onUpdate = () => {}, savedPositions = {}, onPositionChange = () => {},
}) {
  const positions = new Map(Object.entries(savedPositions).filter(([, position]) =>
    hasAudioSource(position) && Number.isFinite(position.time) && position.time >= 0
  ));
  const queues = new Map();
  const shuffleStates = new Map();
  let library;
  let requestedStation;
  let loadedStation;
  let loadedTrack;
  let trackIndex = 0;
  let playRequest = 0;
  let playbackMessage;
  let displayed;
  let shuffleEnabled = false;
  let chapterEnd;

  if (usesRemoteMedia) audio.crossOrigin = "anonymous";
  tune.src = new URL("tune.wav", mediaDirectory);

  const ready = loadLibrary().then(async (manifest) => {
    library = manifest ?? {};
    const available = await hasAudio(library, stationIds);
    if (requestedStation) playStation(requestedStation);
    onUpdate();
    return available;
  });

  async function refreshLibrary() {
    const manifest = await loadLibrary();
    if (!manifest) return false;
    library = manifest;
    if (loadedTrack) {
      const playlist = library[loadedStation];
      trackIndex = sourceIndex(playlist, loadedTrack.src, trackIndex);
      if (trackIndex >= 0) loadedTrack = playlist[trackIndex];
    }
    queues.clear();
    updateCaption();
    onUpdate();
    return true;
  }

  function updateCaption() {
    if (!requestedStation) return;
    const track = requestedStation === loadedStation ? loadedTrack : undefined;
    const chapter = track?.chapters?.findLast(({ start }) => start <= audio.currentTime);
    const credits = chapter ?? track;
    const title = playbackMessage ?? credits?.title ?? "En emisión";
    const artist = playbackMessage ? "" : credits?.artist ?? "";
    const writers = playbackMessage ? "" : credits?.writers ?? "";

    if (
      displayed?.station === requestedStation && displayed.title === title &&
      displayed.artist === artist && displayed.writers === writers
    ) return;
    displayed = { station: requestedStation, title, artist, writers };
    onChange({ title, artist, writers });
  }

  function showTrack(message) {
    playbackMessage = message;
    updateCaption();
    onUpdate();
  }

  function play() {
    const request = ++playRequest;
    prepareShuffle();
    showTrack();
    audio.play().catch((error) => {
      if (request !== playRequest || error.name === "AbortError") return;
      showTrack(error.name === "NotAllowedError" ? "Pulsa la portada para escuchar" : "Audio no disponible");
    });
  }

  function loadTrack(playlist, index, time = 0) {
    trackIndex = index;
    loadedTrack = playlist[index];
    audio.src = authorizedAudioUrl(new URL(loadedTrack.src, mediaDirectory));
    audio.currentTime = time;
    rememberPosition();
    play();
  }

  function rememberPosition() {
    if (!loadedStation || !loadedTrack || audio.error) return;
    const time = audio.currentTime;
    if (!Number.isFinite(time) || time < 0) return;
    const { src } = loadedTrack;
    const previous = positions.get(loadedStation);
    if (previous?.src === src && previous.time === time && previous.index === trackIndex) return;
    positions.set(loadedStation, { src, time, index: trackIndex });
    onPositionChange(loadedStation, { src, time });
  }

  if (usesRemoteMedia) {
    window.addEventListener("radio-media-access-changed", () => {
      if (!loadedTrack) return;
      const time = audio.currentTime;
      const wasPlaying = requestedStation === loadedStation && !audio.paused;
      audio.src = authorizedAudioUrl(new URL(loadedTrack.src, mediaDirectory));
      audio.currentTime = time;
      if (wasPlaying) play();
    });
  }

  function activateStation(id) {
    requestedStation = id;
    if (!library) {
      showTrack("Cargando audio…");
      return null;
    }

    const playlist = library[id];
    if (!playlist?.some(hasAudioSource)) {
      audio.pause();
      ++playRequest;
      showTrack(playlist?.some(hasProviderLink) ? "Abre una pista desde Listas" : "Audio no disponible");
      return null;
    }
    return playlist;
  }

  function changeStation(id) {
    rememberPosition();
    loadedStation = id;
  }

  function playStation(id) {
    const playlist = activateStation(id);
    if (!playlist) return;

    if (loadedStation === id && trackIndex >= 0) {
      if (audio.error) loadTrack(playlist, trackIndex, resumePosition(playlist, positions.get(id))?.time);
      else play();
      return;
    }

    changeStation(id);
    const position = resumePosition(playlist, positions.get(id));
    if (shuffleEnabled && !position) {
      const { playable: queue } = stationQueues(id);
      if (queue.length) {
        const entry = queue[shuffleSelection(id, 1, queue.length, -1)];
        loadTrack(playlist, entry.index, entry.start);
        return;
      }
    }
    loadTrack(playlist, position?.index ?? playlist.findIndex(hasAudioSource), position?.time);
  }

  function pause() {
    requestedStation = undefined;
    displayed = undefined;
    ++playRequest;
    audio.pause();
    rememberPosition();
    tune.pause();
    onUpdate();
  }

  function playTune() {
    if (tune.muted) return;
    tune.currentTime = 0;
    tune.play().catch(() => {});
  }

  function stationQueues(id) {
    const playlist = library?.[id];
    if (!playlist) return emptyQueues;
    if (queues.has(id)) return queues.get(id);

    const hasMusic = playlist.some((item) => hasAudioSource(item) && item.src.includes("/Musica/"));
    const entries = playlist.flatMap((item, index) => {
      if (!hasAudioSource(item)) return [{ ...item, scheduled: true, index, start: 0 }];
      if (item.chapters?.length) {
        return item.chapters
          .filter((chapter) => chapter.trackId !== 6666)
          .map((chapter) => ({ ...chapter, index }));
      }
      if (hasMusic && !item.src.includes("/Musica/") && !item.artist) return [];
      return [{ ...item, index, start: 0 }];
    });
    const result = { entries, playable: entries.filter((entry) => !entry.scheduled) };
    queues.set(id, result);
    return result;
  }

  function getPlayback(id, { playableOnly = false } = {}) {
    const loaded = loadedStation === id && trackIndex >= 0;
    const playing = requestedStation === id && loaded && !audio.paused && !audio.ended;
    const playlist = library?.[id];
    const position = loaded ? { index: trackIndex, time: audio.currentTime } : resumePosition(playlist, positions.get(id));
    const index = position?.index ?? Math.max(0, playlist?.findIndex(hasAudioSource) ?? 0);
    const time = position?.time ?? 0;
    const item = playlist?.[index];
    const chapter = item?.chapters?.findLast((part) => part.start <= time);
    const start = chapter?.start ?? 0;
    const end = item?.chapters?.find((part) => part.start > time)?.start ??
      (loaded && Number.isFinite(audio.duration) ? audio.duration : (item?.durationMs ?? 0) / 1000);
    const { entries, playable } = stationQueues(id);
    const queue = playableOnly ? playable : entries;
    const active = queue.findIndex((entry) => !entry.scheduled && entry.index === index && entry.start === start);
    return {
      queue, playableCount: playable.length, active, playing, index, time, start,
      elapsed: Math.max(0, time - start), duration: Math.max(0, end - start),
    };
  }

  function shuffleState(id, length, active) {
    if (!shuffleStates.has(id)) {
      const history = active < 0 ? [] : [active];
      shuffleStates.set(id, {
        remaining: shuffleDeck(length, active),
        history,
        cursor: history.length - 1,
      });
    }
    return shuffleStates.get(id);
  }

  function shuffleSelection(id, direction, length, active) {
    const state = shuffleState(id, length, active);
    if (direction < 0 && state.cursor >= 0) {
      state.cursor = Math.max(0, state.cursor - 1);
      return state.history[state.cursor];
    }
    if (state.cursor < state.history.length - 1) return state.history[++state.cursor];

    const previous = state.history[state.cursor];
    if (!state.remaining.length) {
      state.remaining = shuffleDeck(length);
      const last = length - 1;
      if (last > 0 && state.remaining[last] === previous) {
        const other = Math.floor(Math.random() * last);
        [state.remaining[last], state.remaining[other]] = [state.remaining[other], state.remaining[last]];
      }
    }
    const next = state.remaining.pop();
    state.history.push(next);
    state.cursor++;
    return next;
  }

  function prepareShuffle() {
    chapterEnd = undefined;
    if (!shuffleEnabled || !loadedStation || requestedStation !== loadedStation) return;
    const { queue, active, time } = getPlayback(loadedStation, { playableOnly: true });
    if (!queue.length) return;
    shuffleState(loadedStation, queue.length, active);
    chapterEnd = loadedTrack?.chapters?.find(({ start }) => start > time)?.start;
  }

  function setShuffle(enabled) {
    if (shuffleEnabled === enabled) return;
    shuffleEnabled = enabled;
    shuffleStates.clear();
    prepareShuffle();
  }

  function playEntry(id, entry) {
    const playlist = activateStation(id);
    if (!playlist) return;
    if (loadedStation === id && trackIndex === entry.index && !audio.error) {
      audio.currentTime = entry.start;
      rememberPosition();
      play();
      return;
    }
    if (loadedStation !== id) changeStation(id);
    loadTrack(playlist, entry.index, entry.start);
  }

  function playQueueEntry(id, selection) {
    const entry = stationQueues(id).entries[selection];
    if (!entry || entry.scheduled) return;
    if (shuffleEnabled) {
      const { queue, active } = getPlayback(id, { playableOnly: true });
      const index = queue.indexOf(entry);
      const state = shuffleState(id, queue.length, active);
      if (state.history[state.cursor] !== index) {
        state.history.splice(state.cursor + 1, state.history.length, index);
        state.cursor++;
        state.remaining = state.remaining.filter((candidate) => candidate !== index);
      }
    }
    playEntry(id, entry);
  }

  function stepQueue(id, direction) {
    const { queue, active, index, time } = getPlayback(id, { playableOnly: true });
    if (!queue.length) return;
    if (shuffleEnabled) {
      playEntry(id, queue[shuffleSelection(id, direction, queue.length, active)]);
      return;
    }
    let next = active + direction;
    if (active < 0) {
      next = direction > 0
        ? queue.findIndex((entry) => entry.index > index || (entry.index === index && entry.start > time))
        : queue.findLastIndex((entry) => entry.index < index || (entry.index === index && entry.start < time));
      if (next < 0 && direction > 0) next = 0;
    }
    playEntry(id, queue[(next + queue.length) % queue.length]);
  }

  function seek(id, seconds) {
    if (requestedStation !== id || loadedStation !== id || trackIndex < 0 || !Number.isFinite(seconds)) return;
    const { start, duration } = getPlayback(id);
    const time = start + Math.max(0, Math.min(seconds, duration));
    if (chapterEnd !== undefined && time >= chapterEnd) {
      stepQueue(id, 1);
      return;
    }
    audio.currentTime = time;
    rememberPosition();
    updateCaption();
    onUpdate();
  }

  audio.addEventListener("ended", () => {
    if (!requestedStation || loadedStation !== requestedStation || !audio.ended) return;
    if (shuffleEnabled && stationQueues(loadedStation).playable.length) {
      stepQueue(loadedStation, 1);
      return;
    }
    const playlist = library[loadedStation];
    if (!playlist?.some(hasAudioSource)) return;
    const next = playlist.findIndex((track, index) => index > trackIndex && hasAudioSource(track));
    loadTrack(playlist, next >= 0 ? next : playlist.findIndex(hasAudioSource));
  });

  audio.addEventListener("error", () => {
    if (audio.error && requestedStation && loadedStation === requestedStation) showTrack("Audio no disponible");
  });

  for (const event of ["timeupdate", "seeked", "loadedmetadata"]) {
    audio.addEventListener(event, () => {
      if (chapterEnd !== undefined && requestedStation && loadedStation === requestedStation &&
          !audio.paused && !audio.seeking && audio.currentTime >= chapterEnd) {
        stepQueue(loadedStation, 1);
        return;
      }
      rememberPosition();
      updateCaption();
      onUpdate();
    });
  }

  return { ready, refreshLibrary, playStation, pause, playTune, getPlayback, playQueueEntry, stepQueue, seek, setShuffle, rememberPosition };
}
