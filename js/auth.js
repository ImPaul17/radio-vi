export let session;

const login = document.getElementById("login-panel");
const form = document.getElementById("login-form");
const errorText = document.getElementById("login-error");
const submit = document.getElementById("login-submit");
const account = document.getElementById("account-controls");
const signOut = document.getElementById("logout-button");

async function request(path, data) {
  const options = { cache: "no-store", signal: AbortSignal.timeout(7000) };
  if (data !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(`/api/${path}`, options);
  if (!response.ok) {
    const error = new Error("Error al conectar con Radio VI.");
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? undefined : response.json();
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
  document.getElementById("account-name").textContent = session.username;
  await import("./app.js");
  account.hidden = false;
}

async function confirmSession() {
  if (!session || document.hidden) return;
  try {
    const current = await request("session");
    if (current.username !== session.username) location.reload();
  } catch (error) {
    if (error.status === 401) location.reload();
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

signOut.addEventListener("click", async () => {
  signOut.disabled = true;
  try {
    await request("logout", {});
    location.reload();
  } catch (error) {
    if (error.status === 401) location.reload();
    else {
      document.getElementById("account-status").textContent = "No se pudo cerrar la sesión.";
      signOut.disabled = false;
    }
  }
});

async function start() {
  showBackground();
  const configured = document.querySelector('meta[name="radio-media-url"]').content.trim();
  if (configured) {
    const origin = new URL(configured);
    if (origin.protocol !== "https:" || origin.username || origin.password) throw new Error("Origen no válido.");
    if (origin.origin !== location.origin) {
      const response = await fetch(new URL("/api/health", origin), {
        credentials: "omit", cache: "no-store", signal: AbortSignal.timeout(6000),
      });
      if (!response.ok) throw new Error("Radio no disponible.");
      const health = await response.json();
      if (health.service !== "radio-vi" || !health.private || !health.ready) throw new Error("Radio no disponible.");
      location.replace(new URL("/", origin));
      return;
    }
  }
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
