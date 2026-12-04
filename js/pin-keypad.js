import { playPinDigit } from "./pin-sounds.js";

const columns = 3;
const directions = {
  left: [0, -1],
  right: [0, 1],
  up: [-1, 0],
  down: [1, 0],
};
const arrowActions = {
  ArrowLeft: "left",
  ArrowRight: "right",
  ArrowUp: "up",
  ArrowDown: "down",
};

export function createPinKeypad(host, { onComplete, onEdit }) {
  host.append(document.getElementById("radio-pin-keypad-template").content.cloneNode(true));
  const title = host.querySelector(".radio-pin-title");
  const hint = host.querySelector(".radio-pin-hint");
  const input = host.querySelector("input");
  const slotContainer = host.querySelector(".radio-pin-slots");
  const keys = [...host.querySelectorAll(".radio-pin-key")];
  const erase = host.querySelector("[data-delete-pin]");
  const rows = Math.ceil(keys.length / columns);
  const slots = Array.from({ length: 12 }, () => {
    const slot = document.createElement("span");
    slot.className = "radio-pin-slot";
    slotContainer.append(slot);
    return slot;
  });
  hint.id = `${host.id}-hint`;
  let length = 4;
  let allowLegacy = false;
  let busy = false;
  let submission;

  function render() {
    const entered = input.value.length;
    const shown = allowLegacy && entered > length ? Math.max(6, entered) : length;
    slots.forEach((slot, index) => {
      slot.hidden = index >= shown;
      slot.classList.toggle("is-filled", index < entered);
      slot.classList.toggle("is-next", index === entered);
    });
    erase.disabled = busy || entered === 0;
  }

  function clearGamepadFocus() {
    host.removeAttribute("data-gamepad-input");
  }

  function clear() {
    clearTimeout(submission);
    input.value = "";
    clearGamepadFocus();
    render();
  }

  function show({ title: label, hint: description = "", length: size = 4,
    allowLegacy: older = false, autocomplete = "new-password" }) {
    length = size;
    allowLegacy = older;
    title.textContent = label;
    hint.hidden = !description;
    hint.textContent = description;
    if (description) input.setAttribute("aria-describedby", hint.id);
    else input.removeAttribute("aria-describedby");
    input.maxLength = allowLegacy ? slots.length : length;
    input.autocomplete = autocomplete;
    clear();
  }

  function setBusy(value) {
    busy = value;
    if (busy) clearTimeout(submission);
    host.setAttribute("aria-busy", String(busy));
    input.disabled = busy;
    for (const key of keys) key.disabled = busy;
    render();
  }

  function focus() {
    input.focus({ preventScroll: true });
  }

  function update(value, digitPressed = false) {
    if (busy) return;
    clearTimeout(submission);
    input.value = value.replace(/[^0-9]/g, "").slice(0, input.maxLength);
    const entered = input.value.length;
    input.setSelectionRange(entered, entered);
    render();
    if (digitPressed) playPinDigit();
    onEdit?.();
    if (entered === length || (allowLegacy && entered > length && entered >= 6)) {
      submission = setTimeout(() => {
        if (!busy && !host.closest("[hidden]")) onComplete(input.value);
      }, 160);
    }
  }

  function editKey(key) {
    if (key === "Backspace") update(input.value.slice(0, -1));
    else if (input.value.length < input.maxLength) update(input.value + key, true);
  }

  function move(action) {
    const [rowDelta, colDelta] = directions[action];
    const index = Math.max(keys.indexOf(document.activeElement), 0);
    const row = Math.floor(index / columns) + rowDelta;
    const column = index % columns;
    if (row < 0 || row >= rows) return;
    const rowKeys = keys.slice(row * columns, (row + 1) * columns);
    if (colDelta) {
      for (let next = column + colDelta; next >= 0 && next < rowKeys.length; next += colDelta) {
        if (!rowKeys[next].disabled) {
          rowKeys[next].focus();
          return;
        }
      }
      return;
    }
    const closest = rowKeys.reduce((best, key, position) => {
      if (key.disabled) return best;
      const distance = Math.abs(position - column);
      return !best || distance < best.distance ? { key, distance } : best;
    }, null);
    closest?.key.focus();
  }

  function handleGamepad(action) {
    if (busy || (action !== "cross" && !Object.hasOwn(directions, action))) return;
    host.setAttribute("data-gamepad-input", "");
    if (action === "cross") {
      const key = keys.includes(document.activeElement) ? document.activeElement : keys[0];
      key.focus();
      key.click();
    } else move(action);
  }

  input.addEventListener("input", (event) => {
    update(input.value, event.inputType === "insertText" && /^[0-9]$/.test(event.data ?? ""));
  });
  input.addEventListener("click", () => input.setSelectionRange(input.value.length, input.value.length));
  host.addEventListener("pointerdown", clearGamepadFocus);
  host.addEventListener("click", (event) => {
    const key = event.target.closest(".radio-pin-key");
    if (!key || key.disabled) return;
    editKey(key === erase ? "Backspace" : key.dataset.digit);
  });
  host.addEventListener("keydown", (event) => {
    if (busy || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    clearGamepadFocus();
    const direction = arrowActions[event.key];
    if (direction) {
      event.preventDefault();
      move(direction);
    } else if (event.target === input && event.key === "Enter") {
      event.preventDefault();
    } else if (event.target !== input && (event.key === "Backspace" || /^[0-9]$/.test(event.key))) {
      event.preventDefault();
      editKey(event.key);
    }
  });

  return { show, setBusy, clear, focus, handleGamepad, clearGamepadFocus };
}
