import { mediaUrl, usesRemoteMedia } from "./media-url.js";
import { accessToken, clearAccess, serviceFetch, updateAccess } from "./media-access.js";
import { wireLoginGamepad } from "./login-gamepad.js";

export let session;

const login = document.getElementById("login-panel");
const form = document.getElementById("login-form");
const errorText = document.getElementById("login-error");
const submit = document.getElementById("login-submit");
const userStep = document.getElementById("login-user-step");
const pinStep = document.getElementById("login-pin-step");
const continueButton = document.getElementById("login-continue");
const pinTitle = document.getElementById("login-pin-title");
const pinHint = document.getElementById("login-pin-hint");
const pinSlots = document.getElementById("login-pin-slots");
const deleteButton = document.getElementById("login-pin-delete");
const backButton = document.getElementById("login-pin-back");
const formatSwitch = document.getElementById("login-pin-format-switch");
const usernameInput = form.elements.username;
const pinInput = form.elements.pin;
const newPinPattern = /^[0-9]{4}$/;
const previousPinPattern = /^[0-9]{6,12}$/;
const slots = Array.from({ length: 12 }, () => {
  const slot = document.createElement("span");
  slot.className = "radio-pin-slot";
  pinSlots.append(slot);
  return slot;
});
const pinSteps = {
  new: {
    title: "Elige un PIN nuevo",
    hint: "Tu cuenta ahora usa un PIN de cuatro cifras.",
  },
  confirm: {
    title: "Confirma tu PIN nuevo",
    hint: "Vuelve a introducir las cuatro cifras.",
  },
};
let step = "username";
let username = "";
let previousPin = "";
let newPin = "";
let submitting = false;
let verificationLength = 4;
let usePreviousFormat = false;
let stopLoginGamepad;
const mobileNoticeKey = "radio-vi-mobile-notice";
const mobileDevice = navigator.userAgentData?.mobile === true || /iPhone|iPod|Android.*Mobile/i.test(navigator.userAgent) || (
  matchMedia("(pointer: coarse)").matches && Math.min(screen.width, screen.height) <= 650
);
document.documentElement.toggleAttribute("data-mobile-radio", mobileDevice);

async function request(path, data) {
  const requestToken = accessToken();
  const options = { cache: "no-store", signal: AbortSignal.timeout(7000) };
  if (data !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await serviceFetch(mediaUrl(`api/${path}`), options);
  const staleSession = usesRemoteMedia && requestToken !== accessToken();
  if (!response.ok) {
    const error = new Error("Error al conectar con Radio VI.");
    error.status = response.status;
    error.staleSession = staleSession;
    if (response.status === 401 && !["login", "pin/migrate", "pin/format"].includes(path) && !staleSession) clearAccess();
    throw error;
  }
  const result = response.status === 204 ? undefined : await response.json();
  if (!usesRemoteMedia || requestToken === accessToken()) updateAccess(result);
  return result;
}

export async function saveStations(stations) {
  try {
    session = await request("stations", { stations });
    return session.stations;
  } catch (error) {
    if (error.status === 401) location.reload();
    throw error;
  }
}

export async function changePin(currentPin, newPin) {
  try {
    session = await request("pin", { currentPin, newPin });
  } catch (error) {
    if (error.status === 401) location.reload();
    throw error;
  }
}

export async function logout() {
  try {
    await request("logout", {});
  } catch (error) {
    if (error.status !== 401) throw error;
  }
  clearAccess();
  location.reload();
}

async function showMobileNotice() {
  if (!mobileDevice) return;
  try {
    if (sessionStorage.getItem(mobileNoticeKey)) return;
  } catch {
    // The notice can still be dismissed when browser storage is unavailable.
  }
  const notice = document.getElementById("mobile-preview");
  const button = document.getElementById("mobile-preview-continue");
  document.body.setAttribute("data-mobile-warning", "");
  void import("./radio-font.js");
  await new Promise((resolve) => {
    notice.addEventListener("close", resolve, { once: true });
    button.addEventListener("click", () => notice.close(), { once: true });
    notice.showModal();
  });
  document.body.removeAttribute("data-mobile-warning");
  try {
    sessionStorage.setItem(mobileNoticeKey, "seen");
  } catch {
    // Continue into Radio VI without persisting the acknowledgement.
  }
}

function showBackground() {
  const photo = document.querySelector(".scene-photo");
  photo.style.backgroundImage = 'url("assets/city.webp")';
  photo.classList.add("visible");
}

async function showUnavailable() {
  const notice = document.getElementById("radio-unavailable");
  const image = notice.querySelector("img");
  document.body.removeAttribute("data-loading-covers");
  document.body.setAttribute("data-radio-unavailable", "");
  login.hidden = true;
  stopLoginGamepad?.();
  notice.hidden = false;
  image.src = image.dataset.src;
  image.decode().then(() => {
    notice.classList.add("has-lettering");
    image.hidden = false;
  }, () => {});
  const { radioFontReady } = await import("./radio-font.js");
  notice.classList.toggle("has-radio-font", await radioFontReady);
}

function showLogin() {
  document.body.removeAttribute("data-loading-covers");
  login.hidden = false;
  void import("./radio-font.js");
  showLoginStep("username");
  stopLoginGamepad = wireLoginGamepad(form);
}

async function enter(accountSession) {
  session = accountSession;
  login.hidden = true;
  stopLoginGamepad?.();
  clearPinMigration();
  form.reset();
  document.body.setAttribute("data-loading-covers", "");
  await import("./app.js");
}

async function confirmSession() {
  if (!session || document.hidden) return;
  try {
    const current = await request("session");
    if (current.username !== session.username) location.reload();
  } catch (error) {
    if (error.status === 401 && !error.staleSession) location.reload();
  }
}

function validPin() {
  if (step !== "verify" || (verificationLength === 4 && !usePreviousFormat)) {
    return newPinPattern.test(pinInput.value);
  }
  if (usePreviousFormat) return previousPinPattern.test(pinInput.value);
  return pinInput.value.length === verificationLength && previousPinPattern.test(pinInput.value);
}

function renderPin() {
  const entered = pinInput.value.length;
  const shown = step !== "verify" ? 4 : usePreviousFormat ? Math.max(6, entered) : verificationLength;
  slots.forEach((slot, index) => {
    slot.hidden = index >= shown;
    slot.classList.toggle("is-filled", index < entered);
    slot.classList.toggle("is-next", index === entered);
  });
  deleteButton.disabled = entered === 0;
  submit.disabled = !validPin();
}

function showLoginStep(nextStep, error = "") {
  step = nextStep;
  form.dataset.loginStep = step;
  const enteringPin = step !== "username";
  userStep.hidden = enteringPin;
  continueButton.disabled = enteringPin;
  usernameInput.readOnly = enteringPin;
  pinStep.hidden = !enteringPin;
  pinStep.disabled = !enteringPin || submitting;
  pinInput.value = "";
  errorText.textContent = error;
  if (!enteringPin) {
    verificationLength = 4;
    usePreviousFormat = false;
    usernameInput.focus();
    return;
  }
  const verifying = step === "verify";
  const details = !verifying ? pinSteps[step] : {
    title: verificationLength > 4 || usePreviousFormat ? "Introduce tu PIN anterior" : "Introduce tu PIN",
    hint: usePreviousFormat ? "Introduce el PIN completo." : `Introduce las ${verificationLength} cifras de tu PIN.`,
  };
  pinTitle.textContent = details.title;
  pinHint.textContent = details.hint;
  formatSwitch.hidden = !verifying || verificationLength !== 4;
  formatSwitch.textContent = usePreviousFormat ? "Usar PIN de cuatro cifras" : "Usar PIN anterior";
  submit.setAttribute("aria-label", verifying ? "Entrar" : "Confirmar PIN");
  pinInput.maxLength = verifying ? (usePreviousFormat ? 12 : verificationLength) : 4;
  pinInput.autocomplete = verifying ? "current-password" : "new-password";
  renderPin();
  if (!submitting) pinInput.focus();
}

function clearPinMigration() {
  previousPin = "";
  newPin = "";
}

function backLoginStep() {
  if (submitting) return;
  newPin = "";
  if (step === "confirm") {
    showLoginStep("new");
    return;
  }
  clearPinMigration();
  showLoginStep(step === "new" ? "verify" : "username");
}

function editPin(key) {
  const value = pinInput.value;
  pinInput.value = key === "Backspace" ? value.slice(0, -1) : (value + key).slice(0, pinInput.maxLength);
  pinInput.setSelectionRange(pinInput.value.length, pinInput.value.length);
  errorText.textContent = "";
  renderPin();
}

pinInput.addEventListener("input", () => {
  pinInput.value = pinInput.value.replace(/[^0-9]/g, "").slice(0, pinInput.maxLength);
  errorText.textContent = "";
  renderPin();
});
pinInput.addEventListener("click", () => {
  pinInput.setSelectionRange(pinInput.value.length, pinInput.value.length);
});
pinStep.addEventListener("click", (event) => {
  const digit = event.target.closest("[data-digit]")?.dataset.digit;
  if (digit !== undefined) editPin(digit);
});
deleteButton.addEventListener("click", () => editPin("Backspace"));
backButton.addEventListener("click", backLoginStep);
formatSwitch.addEventListener("click", () => {
  if (submitting || step !== "verify" || formatSwitch.hidden) return;
  usePreviousFormat = !usePreviousFormat;
  showLoginStep("verify");
});
form.addEventListener("keydown", (event) => {
  if (step === "username" || submitting || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.key === "Escape") {
    event.preventDefault();
    backLoginStep();
  } else if (event.target === pinInput && event.key === "Enter") {
    event.preventDefault();
    if (!submit.disabled) form.requestSubmit(submit);
  } else if (event.target !== pinInput && (event.key === "Backspace" || /^[0-9]$/.test(event.key))) {
    event.preventDefault();
    editPin(event.key);
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitting) return;
  if (step === "username") {
    username = usernameInput.value.trim();
    if (!username) {
      errorText.textContent = "Introduce tu usuario.";
      return;
    }
    errorText.textContent = "";
    submitting = true;
    continueButton.disabled = true;
    usernameInput.readOnly = true;
    try {
      const { length } = await request("pin/format", { username });
      if (Number.isInteger(length) && length >= 6 && length <= 12) verificationLength = length;
    } catch {
      // The verification step can still accept an older PIN when the length is unavailable.
    } finally {
      submitting = false;
      showLoginStep("verify");
    }
    return;
  }
  if (!validPin()) return;
  const pin = pinInput.value;
  if (step === "new") {
    newPin = pin;
    showLoginStep("confirm");
    return;
  }
  const migrating = step === "confirm";
  if (migrating && pin !== newPin) {
    newPin = "";
    showLoginStep("new", "Los PIN no coinciden. Elige el nuevo PIN de nuevo.");
    return;
  }
  errorText.textContent = "";
  submitting = true;
  pinStep.disabled = true;
  try {
    const authenticated = migrating
      ? await request("pin/migrate", { username, currentPin: previousPin, newPin })
      : await request("login", { username, pin });
    if (authenticated.migrationRequired) {
      previousPin = pin;
      verificationLength = pin.length;
      usePreviousFormat = false;
      showLoginStep("new");
    } else await enter(authenticated);
  } catch (error) {
    if (!login.hidden) {
      const message = error.status === 429 ? "Demasiados intentos. Prueba más tarde."
        : [400, 401].includes(error.status) ? "Usuario o PIN incorrectos."
          : migrating ? "No se pudo cambiar el PIN. Vuelve a identificarte."
            : "No se pudo iniciar sesión. Inténtalo de nuevo.";
      clearPinMigration();
      showLoginStep("verify", message);
    } else await showUnavailable();
  } finally {
    submitting = false;
    if (!login.hidden) {
      pinStep.disabled = false;
      pinInput.focus();
    }
  }
});

async function start() {
  showBackground();
  if (usesRemoteMedia) {
    const origin = mediaUrl("");
    if ((location.protocol === "https:" && origin.protocol !== "https:") || origin.username || origin.password) {
      throw new Error("Origen no válido.");
    }
    const response = await serviceFetch(mediaUrl("api/health"), {
      cache: "no-store", signal: AbortSignal.timeout(6000),
    }, false);
    if (!response.ok) throw new Error("Radio no disponible.");
    const health = await response.json();
    if (health.service !== "radio-vi" || !health.private || !health.ready) throw new Error("Radio no disponible.");
  }
  await showMobileNotice();
  try {
    await enter(await request("session"));
  } catch (error) {
    if (error.status === 401) showLogin();
    else throw error;
  }
}

window.addEventListener("pageshow", confirmSession);
window.addEventListener("pagehide", () => {
  if (!login.hidden) {
    clearPinMigration();
    showLoginStep("username");
  }
});
document.addEventListener("visibilitychange", confirmSession);
setInterval(confirmSession, 60000);
void start().catch(showUnavailable);
