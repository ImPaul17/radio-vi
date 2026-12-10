function record(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

export function createListeningState(username) {
  const key = `radio-vi-listening:${username}`;
  const changes = new Map();
  let timer;

  function read() {
    try {
      return record(JSON.parse(localStorage.getItem(key)));
    } catch {
      return {};
    }
  }

  function write(state) {
    try {
      localStorage.setItem(key, JSON.stringify(state));
    } catch {
      // Playback still works when the browser blocks storage.
    }
  }

  const initial = read();
  const tuning = record(initial.tuning);
  const savedPositions = Object.fromEntries(Object.entries(record(initial.positions)).filter(([, position]) =>
    typeof position?.src === "string" && position.src &&
    Number.isFinite(position.time) && position.time >= 0
  ));

  function flush() {
    clearTimeout(timer);
    timer = undefined;
    if (!changes.size) return;
    const state = read();
    write({ ...state, positions: { ...record(state.positions), ...Object.fromEntries(changes) } });
    changes.clear();
  }

  return {
    savedMode: tuning.mode,
    savedStations: record(tuning.stations),
    savedPositions,
    tune(mode, section, stationId) {
      const state = read();
      const stations = { ...record(state.tuning?.stations), [section]: stationId };
      write({ ...state, tuning: { mode, stations } });
    },
    remember(id, position) {
      changes.set(id, position);
      timer ??= setTimeout(flush, 1500);
    },
    flush,
  };
}
