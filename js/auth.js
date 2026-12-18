import { mediaUrl, usesRemoteMedia } from "./media-url.js";
import { accessToken, clearAccess, serviceFetch, updateAccess } from "./media-access.js";
import { wireLoginGamepad } from "./login-gamepad.js";
import { createPinKeypad } from "./pin-keypad.js";
import { playInvalidPin } from "./pin-sounds.js";
import { radioFontReady } from "./radio-font.js";

export let session;

const login = document.getElementById("login-panel");
const form = document.getElementById("login-form");
const errorText = document.getElementById("login-error");
const userStep = document.getElementById("login-user-step");
const pinStep = document.getElementById("login-pin-step");
const continueButton = document.getElementById("login-continue");
const backButton = document.getElementById("login-pin-back");
const usernameInput = form.elements.username;
const keypad = createPinKeypad(pinStep.querySelector("[data-pin-keypad]"), {
  onComplete: completePin,
  onEdit: () => { errorText.textContent = ""; },
});
const pinSteps = {
  verify: {
    title: "Introduce tu PIN",
    hint: "",
  },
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
let recoveryToken = "";
let submitting = false;
let verificationLength = 4;
let stopLoginGamepad;
const rememberedUsernameKey = "radio-vi-last-username";
const pinFormatError = "No se pudo preparar el teclado. Vuelve a pulsar Continuar.";
const mobileNoticeKey = "radio-vi-mobile-notice";
const mobileDevice = navigator.userAgentData?.mobile === true || /iPhone|iPod|Android.*Mobile/i.test(navigator.userAgent) || (
  matchMedia("(pointer: coarse)").matches && Math.min(screen.width, screen.height) <= 650
);
document.documentElement.toggleAttribute("data-mobile-radio", mobileDevice);

const loading = document.getElementById("radio-loading");
const loadingLogo = loading.querySelector(".loading-logo");
const loadingFill = document.getElementById("radio-loading-fill");
const loadingMotion = matchMedia("(prefers-reduced-motion: reduce)");
const loadingFillTime = 4350;
const loadingCompleteTime = 150;
const loadingExitTime = 360;
let loadingStartedAt;
let loadingAnimation;

const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

const loadingBrandReady = Promise.all([
  radioFontReady,
  loadingLogo.decode().catch(() => { loadingLogo.hidden = true; }),
]).then(([fontReady]) => loading.toggleAttribute("data-brand-ready", fontReady));

function beginLoading() {
  if (loadingStartedAt !== undefined) return;
  loadingStartedAt = performance.now();
  document.body.setAttribute("data-loading-covers", "");
  loadingAnimation = loadingFill.animate(
    [{ transform: "scaleX(0)" }, { transform: "scaleX(.94)" }],
    { duration: loadingFillTime, fill: "forwards" },
  );
}

export async function finishLoading(waitForRadio = false) {
  if (loadingStartedAt === undefined) return;
  if (waitForRadio) {
    const elapsed = performance.now() - loadingStartedAt;
    await Promise.all([
      wait(Math.max(0, loadingFillTime - elapsed)),
      Promise.race([loadingBrandReady, wait(Math.max(0, 6000 - elapsed))]),
    ]);
    loadingAnimation.finish();
    const completion = loadingFill.animate(
      [{ transform: "scaleX(.94)" }, { transform: "scaleX(1)" }],
      { duration: loadingCompleteTime, fill: "forwards", easing: "ease-out" },
    );
    loadingAnimation.cancel();
    loadingAnimation = completion;
    await completion.finished;
  }
  document.body.setAttribute("data-loading-exit", waitForRadio ? "radio" : "");
  if (!loadingMotion.matches) await wait(loadingExitTime);
  document.body.removeAttribute("data-loading-covers");
  document.body.removeAttribute("data-loading-exit");
  loadingAnimation.cancel();
  loadingStartedAt = undefined;
}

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

async function getPinLength(username) {
  const { length } = await request("pin/format", { username });
  if (length === 4 || (Number.isInteger(length) && length >= 6 && length <= 12)) return length;
  throw new Error("El servidor no pudo indicar la longitud del PIN.");
}

export async function redeemPromotion(code) {
  try {
    return await request("promotions", { code });
  } catch (error) {
    if (error.status === 401 && !error.staleSession) location.reload();
    throw error;
  }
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

export async function verifyPin(currentPin) {
  try {
    await request("pin/verify", { currentPin });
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
  document.body.setAttribute("data-radio-unavailable", "");
  login.hidden = true;
  stopLoginGamepad?.();
  notice.hidden = false;
  image.src = image.dataset.src;
  image.decode().then(() => {
    notice.classList.add("has-lettering");
    image.hidden = false;
  }, () => {});
  await finishLoading();
  notice.classList.toggle("has-radio-font", await radioFontReady);
}

async function showLogin(initialStep = "username", error = "") {
  await finishLoading();
  login.hidden = false;
  showLoginStep(initialStep, error);
  stopLoginGamepad = wireLoginGamepad(form, keypad);
}

async function showRememberedLogin() {
  let remembered;
  try {
    remembered = localStorage.getItem(rememberedUsernameKey);
  } catch {
    // The username can still be entered normally if storage is blocked.
  }
  if (!remembered || remembered.length > usernameInput.maxLength) {
    return showLogin();
  }
  usernameInput.value = username = remembered;
  try {
    verificationLength = await getPinLength(username);
  } catch {
    return showLogin("username", pinFormatError);
  }
  return showLogin("verify");
}

async function chooseMobileMode() {
  try {
    const response = await serviceFetch(mediaUrl("controller/available"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      cache: "no-store",
      signal: AbortSignal.timeout(2500),
    });
    if (!response.ok || (await response.json()).available !== true) return "play";
  } catch {
    return "play";
  }

  const choice = document.getElementById("mobile-mode-choice");
  choice.returnValue = "play";
  document.body.setAttribute("data-mobile-choice", "");
  await new Promise((resolve) => {
    choice.addEventListener("close", resolve, { once: true });
    choice.showModal();
  });
  document.body.removeAttribute("data-mobile-choice");
  return choice.returnValue;
}

async function enter(accountSession) {
  session = accountSession;
  try {
    localStorage.setItem(rememberedUsernameKey, accountSession.username);
  } catch {
    // Remembering the account is optional when storage is unavailable.
  }
  login.hidden = true;
  stopLoginGamepad?.();
  recoveryToken = "";
  clearPinMigration();
  keypad.clear();
  form.reset();
  beginLoading();
  if (mobileDevice && (await chooseMobileMode()) === "controller") {
    window.addEventListener("pageshow", function resumeRadio({ persisted }) {
      if (!persisted) return;
      window.removeEventListener("pageshow", resumeRadio);
      void import("./app.js").catch(showUnavailable);
    });
    location.assign(new URL("../controller.html#cuenta", import.meta.url));
    return;
  }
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

function showLoginStep(nextStep, error = "") {
  step = nextStep;
  form.dataset.loginStep = step;
  const enteringPin = step !== "username";
  userStep.hidden = enteringPin;
  continueButton.disabled = enteringPin;
  usernameInput.readOnly = enteringPin;
  pinStep.hidden = !enteringPin;
  pinStep.disabled = !enteringPin || submitting;
  errorText.textContent = error;
  if (!enteringPin) {
    keypad.clear();
    verificationLength = 4;
    usernameInput.focus();
    return;
  }
  const verifying = step === "verify";
  const details = pinSteps[step];
  keypad.show({
    ...details,
    title: verifying && verificationLength > 4 ? "Introduce tu PIN ANTIGUO" : details.title,
    ...(verifying ? { hint: `Cuenta ${username}` } : {}),
    ...(step === "new" && recoveryToken ? { hint: "Recupera el acceso con un PIN de cuatro cifras." } : {}),
    length: verifying ? verificationLength : 4,
    allowLegacy: verifying,
    autocomplete: verifying ? "current-password" : "new-password",
  });
  if (!submitting) keypad.focus();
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
  if (recoveryToken) {
    recoveryToken = "";
    location.reload();
    return;
  }
  clearPinMigration();
  showLoginStep(step === "new" ? "verify" : "username");
}

backButton.addEventListener("click", backLoginStep);
form.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || step === "username" || submitting || event.ctrlKey || event.altKey || event.metaKey) return;
  event.preventDefault();
  backLoginStep();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitting || step !== "username") return;
  username = usernameInput.value.trim();
  if (!username) {
    errorText.textContent = "Introduce tu usuario.";
    return;
  }
  errorText.textContent = "Comprobando usuario…";
  submitting = true;
  continueButton.disabled = true;
  usernameInput.readOnly = true;
  try {
    verificationLength = await getPinLength(username);
    submitting = false;
    showLoginStep("verify");
  } catch {
    submitting = false;
    showLoginStep("username", pinFormatError);
  }
});

async function completePin(pin) {
  if (submitting || step === "username" || login.hidden) return;
  if (step === "new") {
    newPin = pin;
    showLoginStep("confirm");
    return;
  }
  const migrating = step === "confirm";
  if (migrating && pin !== newPin) {
    newPin = "";
    playInvalidPin();
    showLoginStep("new", "Los PIN no coinciden. Elige el nuevo PIN de nuevo.");
    return;
  }
  errorText.textContent = "";
  submitting = true;
  keypad.setBusy(true);
  pinStep.disabled = true;
  try {
    let authenticated;
    if (recoveryToken) authenticated = await request("pin/recover", { token: recoveryToken, newPin });
    else if (migrating) authenticated = await request("pin/migrate", { username, currentPin: previousPin, newPin });
    else authenticated = await request("login", { username, pin });
    if (authenticated.migrationRequired) {
      previousPin = pin;
      verificationLength = pin.length;
      showLoginStep("new");
    } else await enter(authenticated);
  } catch (error) {
    if (!login.hidden) {
      clearPinMigration();
      if (recoveryToken) {
        if (error.status === 410) {
          recoveryToken = "";
          playInvalidPin();
          showLoginStep("username", "El enlace ya no es válido. Pide uno nuevo al administrador.");
        } else {
          showLoginStep("new", error.status === 429 ? "Demasiados intentos. Prueba más tarde."
            : "No se pudo guardar el PIN. Vuelve a intentarlo.");
        }
      } else {
        if (error.status === 401) playInvalidPin();
        const message = error.status === 429 ? "Demasiados intentos. Prueba más tarde."
          : [400, 401].includes(error.status) ? "Usuario o PIN incorrectos."
            : migrating ? "No se pudo cambiar el PIN. Vuelve a identificarte."
              : "No se pudo iniciar sesión. Inténtalo de nuevo.";
        showLoginStep("verify", message);
      }
    } else await showUnavailable();
  } finally {
    submitting = false;
    keypad.setBusy(false);
    if (!login.hidden) {
      pinStep.disabled = step === "username";
      if (step !== "username") keypad.focus();
    }
  }
}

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
  const recovery = /^#recovery=([A-Za-z0-9_-]{43})$/.exec(location.hash);
  if (recovery) {
    recoveryToken = recovery[1];
    history.replaceState(history.state, "", location.pathname + location.search);
    return showLogin("new");
  }
  try {
    await enter(await request("session"));
  } catch (error) {
    if (error.status === 401) await showRememberedLogin();
    else throw error;
  }
}

window.addEventListener("pageshow", confirmSession);
window.addEventListener("radio-session-changed", () => {
  if (session) location.reload();
});
window.addEventListener("pagehide", () => {
  if (!login.hidden) {
    recoveryToken = "";
    clearPinMigration();
    showLoginStep("username");
  }
});
document.addEventListener("visibilitychange", confirmSession);
setInterval(confirmSession, 60000);
beginLoading();
void start().catch(showUnavailable);
