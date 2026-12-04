import { bindSwipe } from "./controls.js";
import { createPinKeypad } from "./pin-keypad.js";
import { playInvalidPin } from "./pin-sounds.js";

const pinTitles = {
  current: "PIN actual",
  new: "PIN nuevo",
  confirm: "Confirma el PIN nuevo",
};

export function createAccountPanel({ getUsername, getPinLength, onVerifyPin, onChangePin, onLogout, onViewChange, onMove, onSelect }) {
  const panel = document.getElementById("account-panel");
  const name = document.getElementById("account-name");
  const options = document.getElementById("account-options");
  const guide = document.getElementById("account-guide");
  const selectButton = document.getElementById("account-select");
  const stops = options.querySelectorAll(".settings-stop");
  const change = document.getElementById("account-change-pin");
  const pinPanel = document.getElementById("account-pin-form");
  const status = document.getElementById("account-status");
  const exit = document.getElementById("account-exit");
  const logout = document.getElementById("logout-button");
  const choices = [change, logout];
  const controls = panel.querySelectorAll("button");
  const keypad = createPinKeypad(pinPanel, {
    onComplete: completePin,
    onEdit() { status.textContent = ""; },
  });
  let selected = 0;
  let busy = false;
  let pinStep;
  let pinLookup;
  let currentLength = 4;
  let currentPin = "";
  let newPin = "";
  options.style.setProperty("--guide-last", choices.length - 1);

  function setBusy(value) {
    busy = value;
    for (const control of controls) control.disabled = value;
    keypad.setBusy(value);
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
    status.textContent = "";
    name.textContent = getUsername();
    panel.hidden = false;
    onViewChange(true);
    select(0);
    selectButton.focus({ preventScroll: true });
  }

  function showPinStep(step, message = "") {
    pinStep = step;
    pinPanel.dataset.pinStep = step;
    pinPanel.hidden = false;
    const current = step === "current";
    keypad.show({
      title: pinTitles[step],
      length: current ? currentLength : 4,
      allowLegacy: current,
      autocomplete: current ? "current-password" : "new-password",
    });
    status.textContent = message;
    keypad.focus();
  }

  async function openPinForm() {
    options.hidden = true;
    change.setAttribute("aria-expanded", "true");
    pinStep = "loading";
    status.textContent = "Preparando el teclado…";
    exit.focus({ preventScroll: true });
    const lookup = getPinLength(getUsername());
    pinLookup = lookup;
    const length = await lookup;
    if (pinLookup !== lookup) return;
    pinLookup = undefined;
    currentLength = length;
    showPinStep("current");
  }

  function clearPins() {
    currentPin = "";
    newPin = "";
    keypad.clear();
  }

  function closePinForm(message = "") {
    clearPins();
    pinStep = undefined;
    pinLookup = undefined;
    delete pinPanel.dataset.pinStep;
    pinPanel.hidden = true;
    options.hidden = false;
    change.setAttribute("aria-expanded", "false");
    status.textContent = message;
    selectButton.focus({ preventScroll: true });
  }

  function close() {
    if (busy || panel.hidden) return;
    if (pinStep) {
      onSelect?.();
      if (pinStep === "confirm") {
        newPin = "";
        showPinStep("new");
      } else if (pinStep === "new") {
        clearPins();
        showPinStep("current");
      } else closePinForm();
      return;
    }
    status.textContent = "";
    panel.hidden = true;
    onViewChange(false);
  }

  function completePin(pin) {
    if (busy) return;
    if (pinStep === "current") {
      void verifyCurrentPin(pin);
    } else if (pinStep === "new") {
      newPin = pin;
      showPinStep("confirm");
    } else if (pinStep === "confirm") {
      if (pin === newPin) void savePin();
      else {
        newPin = "";
        playInvalidPin();
        showPinStep("new", "Los PIN no coinciden. Elige el nuevo PIN de nuevo.");
      }
    }
  }

  function verificationError(error, fallback) {
    if (error.status === 403) {
      playInvalidPin();
      return "El PIN actual es incorrecto.";
    }
    if (error.status === 429) return "Demasiados intentos. Prueba más tarde.";
    return fallback;
  }

  async function verifyCurrentPin(pin) {
    setBusy(true);
    status.textContent = "Comprobando el PIN…";
    let failure;
    try {
      await onVerifyPin(pin);
    } catch (error) {
      failure = verificationError(error, "No se pudo comprobar el PIN. Vuelve a intentarlo.");
    } finally {
      setBusy(false);
    }
    if (failure) {
      clearPins();
      showPinStep("current", failure);
    } else {
      currentPin = pin;
      showPinStep("new");
    }
  }

  async function savePin() {
    setBusy(true);
    onSelect?.();
    status.textContent = "Actualizando el PIN…";
    let failure;
    try {
      await onChangePin(currentPin, newPin);
    } catch (error) {
      const fallback = error.status === 400 ? "El PIN nuevo debe tener cuatro cifras."
        : "No se pudo cambiar el PIN. Vuelve a intentarlo.";
      failure = verificationError(error, fallback);
    } finally {
      setBusy(false);
    }
    if (failure) {
      clearPins();
      showPinStep("current", failure);
    } else closePinForm("PIN actualizado.");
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

  function handleKeypadAction(action) {
    if (action === "exitMenu" || action === "toggleSettings") close();
    else if (!pinPanel.hidden && !busy) keypad.handleGamepad(action);
  }

  panel.addEventListener("keydown", (event) => {
    if (pinStep || event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    moveSelection(event.key === "ArrowUp" ? -1 : 1);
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
    void openPinForm();
  });
  logout.addEventListener("click", signOut);
  exit.addEventListener("click", close);

  return {
    open, close, moveFocus: moveSelection, handleKeypadAction,
    getKeypadContext: () => pinStep ? `account-pin-${pinStep}` : null,
    isOpen: () => !panel.hidden,
    activateFocus() {
      if (!busy && panel.contains(document.activeElement)) document.activeElement.click();
    },
  };
}
