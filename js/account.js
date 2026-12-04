const pinPattern = /^[0-9]{6,12}$/;

export function createAccountPanel({ getUsername, onChangePin, onLogout, onViewChange }) {
  const panel = document.getElementById("account-panel");
  const name = document.getElementById("account-name");
  const options = document.getElementById("account-options");
  const change = document.getElementById("account-change-pin");
  const form = document.getElementById("account-pin-form");
  const { currentPin, newPin, confirmPin } = form.elements;
  const save = document.getElementById("account-pin-save");
  const status = document.getElementById("account-status");
  const exit = document.getElementById("account-exit");
  const logout = document.getElementById("logout-button");
  const choices = [change, logout];
  const controls = panel.querySelectorAll("button, input");
  let busy = false;

  function setBusy(value) {
    busy = value;
    for (const control of controls) control.disabled = value;
  }

  function open() {
    if (!panel.hidden) return;
    form.reset();
    status.textContent = "";
    name.textContent = getUsername();
    panel.hidden = false;
    onViewChange(true);
    change.focus({ preventScroll: true });
  }

  function showPinForm(open) {
    form.reset();
    status.textContent = "";
    form.hidden = !open;
    options.hidden = open;
    change.setAttribute("aria-expanded", String(open));
    (open ? currentPin : change).focus({ preventScroll: true });
  }

  function close() {
    if (busy || panel.hidden) return;
    if (!form.hidden) {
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
    if (!pinPattern.test(currentPin.value) || !pinPattern.test(newPin.value)) {
      status.textContent = "Usa entre 6 y 12 dígitos en cada PIN.";
      (pinPattern.test(currentPin.value) ? newPin : currentPin).focus();
      return;
    }
    if (newPin.value !== confirmPin.value) {
      status.textContent = "El PIN nuevo y su confirmación no coinciden.";
      confirmPin.focus();
      return;
    }

    setBusy(true);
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
        status.textContent = "El PIN nuevo debe tener entre 6 y 12 dígitos.";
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
    setBusy(true);
    status.textContent = "Cerrando sesión…";
    try {
      await onLogout();
    } catch {
      status.textContent = "No se pudo cerrar la sesión. Vuelve a intentarlo.";
      setBusy(false);
      logout.focus({ preventScroll: true });
    }
  }

  function moveFocus(direction) {
    if (busy) return;
    const visible = form.hidden ? choices : [exit, currentPin, newPin, confirmPin, save];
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
  for (const choice of choices) {
    choice.addEventListener("focus", () => {
      for (const option of choices) option.toggleAttribute("data-selected", option === choice);
    });
  }
  change.addEventListener("click", () => { if (!busy) showPinForm(true); });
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
