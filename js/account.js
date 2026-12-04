import { bindSwipe } from "./controls.js";

const currentPinPattern = /^(?:[0-9]{4}|[0-9]{6,12})$/;
const newPinPattern = /^[0-9]{4}$/;

export function createAccountPanel({ getUsername, onChangePin, onLogout, onViewChange, onMove, onSelect }) {
  const panel = document.getElementById("account-panel");
  const name = document.getElementById("account-name");
  const options = document.getElementById("account-options");
  const guide = document.getElementById("account-guide");
  const selectButton = document.getElementById("account-select");
  const stops = options.querySelectorAll(".settings-stop");
  const change = document.getElementById("account-change-pin");
  const form = document.getElementById("account-pin-form");
  const { currentPin, newPin, confirmPin } = form.elements;
  const save = document.getElementById("account-pin-save");
  const status = document.getElementById("account-status");
  const exit = document.getElementById("account-exit");
  const logout = document.getElementById("logout-button");
  const choices = [change, logout];
  const controls = panel.querySelectorAll("button, input");
  let selected = 0;
  let busy = false;
  options.style.setProperty("--guide-last", choices.length - 1);

  function setBusy(value) {
    busy = value;
    for (const control of controls) control.disabled = value;
  }

  function select(index) {
    selected = index;
    options.style.setProperty("--guide-index", index);
    stops.forEach((stop, position) => stop.setAttribute("aria-pressed", String(position === index)));
    selectButton.setAttribute("aria-label", `Confirmar ${choices[index].textContent.trim()}`);
  }

  function moveSelection(direction) {
    const index = Math.max(0, Math.min(choices.length - 1, selected + direction));
    if (busy || index === selected) return;
    select(index);
    selectButton.focus({ preventScroll: true });
    onMove?.();
  }

  function open() {
    if (!panel.hidden) return;
    form.reset();
    status.textContent = "";
    name.textContent = getUsername();
    panel.hidden = false;
    onViewChange(true);
    select(0);
    selectButton.focus({ preventScroll: true });
  }

  function showPinForm(open) {
    form.reset();
    status.textContent = "";
    form.hidden = !open;
    options.hidden = open;
    change.setAttribute("aria-expanded", String(open));
    (open ? currentPin : selectButton).focus({ preventScroll: true });
  }

  function close() {
    if (busy || panel.hidden) return;
    if (!form.hidden) {
      onSelect?.();
      showPinForm(false);
      return;
    }
    status.textContent = "";
    panel.hidden = true;
    onViewChange(false);
  }

  async function changePin(event) {
    event.preventDefault();
    if (busy) return;
    if (!currentPinPattern.test(currentPin.value)) {
      status.textContent = "Introduce tu PIN actual.";
      currentPin.focus();
      return;
    }
    if (!newPinPattern.test(newPin.value)) {
      status.textContent = "El PIN nuevo debe tener cuatro cifras.";
      newPin.focus();
      return;
    }
    if (newPin.value !== confirmPin.value) {
      status.textContent = "El PIN nuevo y su confirmación no coinciden.";
      confirmPin.focus();
      return;
    }

    setBusy(true);
    onSelect?.();
    status.textContent = "Actualizando el PIN…";
    let focusAfterSave = save;
    try {
      await onChangePin(currentPin.value, newPin.value);
      form.reset();
      status.textContent = "PIN actualizado.";
    } catch (error) {
      if (error.status === 403) {
        status.textContent = "El PIN actual es incorrecto.";
        currentPin.value = "";
        focusAfterSave = currentPin;
      } else if (error.status === 429) {
        status.textContent = "Demasiados intentos. Prueba más tarde.";
      } else if (error.status === 400) {
        status.textContent = "El PIN nuevo debe tener cuatro cifras.";
        focusAfterSave = newPin;
      } else {
        status.textContent = "No se pudo cambiar el PIN. Vuelve a intentarlo.";
      }
    } finally {
      setBusy(false);
      focusAfterSave.focus({ preventScroll: true });
    }
  }

  async function signOut() {
    if (busy) return;
    select(1);
    onSelect?.();
    setBusy(true);
    status.textContent = "Cerrando sesión…";
    try {
      await onLogout();
    } catch {
      status.textContent = "No se pudo cerrar la sesión. Vuelve a intentarlo.";
      setBusy(false);
      selectButton.focus({ preventScroll: true });
    }
  }

  function moveFocus(direction) {
    if (busy) return;
    if (form.hidden) {
      moveSelection(direction);
      return;
    }
    const visible = [exit, currentPin, newPin, confirmPin, save];
    const active = visible.indexOf(document.activeElement);
    const start = active < 0 && direction < 0 ? 0 : active;
    visible[(start + direction + visible.length) % visible.length].focus();
  }

  panel.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    moveFocus(event.key === "ArrowUp" ? -1 : 1);
  });
  choices.forEach((choice, index) => choice.addEventListener("focus", () => select(index)));
  stops.forEach((stop, index) => stop.addEventListener("click", () => moveSelection(index - selected)));
  bindSwipe(guide, (x, y) => {
    if (Math.abs(y) >= Math.abs(x)) moveSelection(Math.sign(y));
  }, (distance) => {
    options.classList.toggle("dragging", distance !== null);
    if (distance === null) options.style.removeProperty("--guide-drag-offset");
    else options.style.setProperty("--guide-drag-offset", `${distance}px`);
  });
  selectButton.addEventListener("click", () => { if (!busy) choices[selected].click(); });
  change.addEventListener("click", () => {
    if (busy) return;
    select(0);
    onSelect?.();
    showPinForm(true);
  });
  form.addEventListener("submit", changePin);
  logout.addEventListener("click", signOut);
  exit.addEventListener("click", close);

  return {
    open, close, moveFocus,
    isOpen: () => !panel.hidden,
    activateFocus() {
      if (!busy && panel.contains(document.activeElement)) document.activeElement.click();
    },
  };
}
