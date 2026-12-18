import { renderStationName } from "./station-name.js";

const stationArrow = new URL("../assets/station-arrow.png", import.meta.url);

function searchKey(value) {
  return value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function stationAction(action, label, icon) {
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.action = action;
  button.setAttribute("aria-label", label);
  button.title = label;
  if (icon) {
    button.textContent = icon;
  } else {
    const arrow = document.createElement("img");
    arrow.src = stationArrow;
    arrow.alt = "";
    arrow.width = 20;
    arrow.height = 20;
    arrow.draggable = false;
    button.append(arrow);
  }
  return button;
}

function stationRow(station, actions) {
  const row = document.createElement("li");
  row.className = "station-editor-row";
  row.dataset.station = station.id;

  const cover = document.createElement("img");
  cover.alt = "";
  cover.width = 42;
  cover.height = 42;
  cover.src = new URL(station.cover, new URL("../", import.meta.url));
  cover.draggable = false;

  const caption = document.createElement("span");
  const title = document.createElement("strong");
  renderStationName(title, station.name, station.id);
  title.toggleAttribute("data-gold", Boolean(station.gold));
  const section = document.createElement("small");
  section.textContent = station.section;
  caption.append(title, section);

  const controls = document.createElement("span");
  controls.className = "station-editor-actions";
  controls.append(...actions);
  row.append(cover, caption, controls);
  return row;
}

export function createMyStationsEditor({ stations, getSelected, onViewChange, onSave }) {
  const panel = document.getElementById("my-stations-dialog");
  const orderList = document.getElementById("my-stations-order");
  const orderEmpty = document.getElementById("my-stations-order-empty");
  const resultsList = document.getElementById("my-stations-results");
  const resultsEmpty = document.getElementById("my-stations-results-empty");
  const search = document.getElementById("my-stations-find");
  const saveButton = document.getElementById("my-stations-save");
  const exitButton = document.getElementById("my-stations-exit");
  const status = document.getElementById("my-stations-status");
  const catalog = new Map(stations.map((station) => [station.id, station]));
  const searchKeys = new Map(stations.map(({ id, name, section }) => [id, searchKey(`${name} ${section}`)]));
  let saved = [];
  let draft = [];
  let draggedId;
  let dropRow;
  let saving = false;

  function renderResults() {
    const terms = searchKey(search.value).split(" ").filter(Boolean);
    const selected = new Set(draft);
    const available = stations.filter(({ id }) => !selected.has(id) && terms.every((term) => searchKeys.get(id).includes(term)));
    resultsList.replaceChildren(...available.map((station) => {
      const add = stationAction("add", `Añadir ${station.name}`, "+");
      add.disabled = saving;
      return stationRow(station, [add]);
    }));
    resultsList.hidden = !available.length;
    resultsEmpty.hidden = Boolean(available.length);
    resultsEmpty.textContent = terms.length ? "No hay resultados para esta búsqueda." : "Sin emisoras disponibles.";
  }

  function renderOrder() {
    orderList.replaceChildren(...draft.map((id, index) => {
      const station = catalog.get(id);
      const up = stationAction("up", `Subir ${station.name}`);
      const down = stationAction("down", `Bajar ${station.name}`);
      const remove = stationAction("remove", `Quitar ${station.name}`, "−");
      up.disabled = saving || index === 0;
      down.disabled = saving || index === draft.length - 1;
      remove.disabled = saving;
      const row = stationRow(station, [up, down, remove]);
      row.draggable = !saving;
      return row;
    }));
    orderList.hidden = !draft.length;
    orderEmpty.hidden = Boolean(draft.length);
    saveButton.disabled = saving || (draft.length === saved.length && draft.every((id, index) => id === saved[index]));
  }

  function render() {
    renderOrder();
    renderResults();
  }

  function open() {
    if (!panel.hidden) return;
    saved = [...new Set(getSelected().filter((id) => catalog.has(id)))];
    draft = [...saved];
    search.value = "";
    status.textContent = "";
    render();
    panel.hidden = false;
    onViewChange(true);
    const firstAction = resultsList.querySelector("button") ?? orderList.querySelector("button:enabled") ?? exitButton;
    firstAction.focus({ preventScroll: true });
  }

  function hide() {
    panel.hidden = true;
    clearDrag();
    onViewChange(false);
  }

  function close() {
    if (!saving && !panel.hidden) hide();
  }

  function selectAction(list, index, action, fallback) {
    const row = list.children[Math.min(index, list.children.length - 1)];
    const button = row?.querySelector(`button[data-action="${action}"]:enabled`) ?? row?.querySelector("button:enabled");
    (button ?? fallback).focus();
  }

  function applyOrder({ target }) {
    const row = target.closest("li[data-station]");
    const button = target.closest("button[data-action]");
    if (!row || !button || saving) return;
    const id = row.dataset.station;
    let index = draft.indexOf(id);
    const action = button.dataset.action;
    if (action === "remove") {
      draft.splice(index, 1);
      render();
    } else {
      const next = index + (action === "up" ? -1 : 1);
      if (next < 0 || next >= draft.length) return;
      draft.splice(index, 1);
      draft.splice(next, 0, id);
      index = next;
      renderOrder();
    }
    status.textContent = "";
    selectAction(orderList, index, action, search);
  }

  function addStation({ target }) {
    const row = target.closest("li[data-station]");
    if (!row || saving) return;
    const index = [...resultsList.children].indexOf(row);
    draft.push(row.dataset.station);
    status.textContent = "";
    render();
    selectAction(resultsList, index, "add", saveButton.disabled ? exitButton : saveButton);
  }

  function clearDrag() {
    dropRow?.removeAttribute("data-drop");
    dropRow = undefined;
    draggedId = undefined;
  }

  async function save() {
    if (saveButton.disabled) return;
    saving = true;
    status.textContent = "Guardando cambios…";
    exitButton.disabled = true;
    search.disabled = true;
    render();
    try {
      await onSave(draft);
      hide();
    } catch {
      status.textContent = "No se guardaron los cambios. Inténtalo otra vez.";
    } finally {
      saving = false;
      exitButton.disabled = false;
      search.disabled = false;
      render();
      if (!panel.hidden) saveButton.focus();
    }
  }

  function moveFocus(direction) {
    const controls = [...panel.querySelectorAll("button:enabled, input:enabled")];
    if (!controls.length) return;
    const current = controls.indexOf(document.activeElement);
    const start = current < 0 && direction < 0 ? 0 : current;
    const next = (start + direction + controls.length) % controls.length;
    controls[next].focus();
  }

  panel.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    moveFocus(event.key === "ArrowUp" ? -1 : 1);
  });
  exitButton.addEventListener("click", close);
  saveButton.addEventListener("click", save);
  search.addEventListener("input", renderResults);
  resultsList.addEventListener("click", addStation);
  orderList.addEventListener("click", applyOrder);
  orderList.addEventListener("dragstart", (event) => {
    const row = event.target.closest("li[data-station]");
    if (!row || saving) return;
    draggedId = row.dataset.station;
    event.dataTransfer.setData("text/plain", draggedId);
    event.dataTransfer.effectAllowed = "move";
  });
  orderList.addEventListener("dragover", (event) => {
    const row = event.target.closest("li[data-station]");
    if (dropRow !== row || row?.dataset.station === draggedId) dropRow?.removeAttribute("data-drop");
    if (!draggedId || !row || row.dataset.station === draggedId) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const box = row.getBoundingClientRect();
    row.dataset.drop = event.clientY < box.top + box.height / 2 ? "before" : "after";
    dropRow = row;
  });
  orderList.addEventListener("drop", (event) => {
    if (!draggedId || !dropRow?.dataset.drop) return;
    event.preventDefault();
    const index = draft.indexOf(draggedId);
    const next = draft.indexOf(dropRow.dataset.station) + Number(dropRow.dataset.drop === "after");
    draft.splice(index, 1);
    draft.splice(next - Number(index < next), 0, draggedId);
    clearDrag();
    status.textContent = "";
    renderOrder();
  });
  orderList.addEventListener("dragend", clearDrag);
  return {
    open, close, moveFocus,
    addStations(added) {
      for (const station of added) {
        catalog.set(station.id, station);
        searchKeys.set(station.id, searchKey(`${station.name} ${station.section}`));
      }
      if (!panel.hidden && !saving) renderResults();
    },
    isOpen: () => !panel.hidden,
    activateFocus: () => document.activeElement?.click(),
  };
}
