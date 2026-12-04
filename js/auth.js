import { mediaUrl, usesRemoteMedia } from "./media-url.js";
import { accessToken, clearAccess, serviceFetch, updateAccess } from "./media-access.js";

export let session;

const login = document.getElementById("login-panel");
const form = document.getElementById("login-form");
const errorText = document.getElementById("login-error");
const submit = document.getElementById("login-submit");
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
    if (response.status === 401 && path !== "login" && !staleSession) clearAccess();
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
  form.elements.username.focus();
}

async function enter(accountSession) {
  session = accountSession;
  login.hidden = true;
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

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  errorText.textContent = "";
  submit.disabled = true;
  try {
    const authenticated = await request("login", {
      username: form.elements.username.value,
      pin: form.elements.pin.value,
    });
    await enter(authenticated);
  } catch (error) {
    if (!login.hidden) {
      errorText.textContent = error.status === 429 ? "Demasiados intentos. Prueba más tarde."
        : [400, 401].includes(error.status) ? "Usuario o PIN incorrectos."
          : "No se pudo iniciar sesión. Inténtalo de nuevo.";
      form.elements.pin.value = "";
      form.elements.pin.focus();
    } else await showUnavailable();
  } finally {
    submit.disabled = false;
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
document.addEventListener("visibilitychange", confirmSession);
setInterval(confirmSession, 60000);
void start().catch(showUnavailable);
