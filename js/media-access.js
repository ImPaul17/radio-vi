import { mediaUrl, usesRemoteMedia } from "./media-url.js";

const storageKey = "radio-vi-server-session";
const server = mediaUrl("");
const persistentKey = `${storageKey}:${server.origin}`;
const sessionPattern = /^[A-Za-z0-9_-]{43}$/;
let token;
let mediaToken;
let usingLegacyStorage = false;

function parseToken(value) {
  try {
    const saved = JSON.parse(value);
    if (saved?.origin === server.origin && typeof saved.token === "string" && sessionPattern.test(saved.token)) {
      return saved.token;
    }
  } catch {
    // Ignore storage written by an older or incomplete visit.
  }
}

function readToken(storageName, key) {
  try {
    return parseToken(window[storageName].getItem(key));
  } catch {
    return undefined;
  }
}

if (usesRemoteMedia) {
  token = readToken("localStorage", persistentKey);
  if (!token) {
    token = readToken("sessionStorage", storageKey);
    usingLegacyStorage = Boolean(token);
  }
  window.addEventListener("storage", (event) => {
    if (event.storageArea !== localStorage) return;
    if (event.key !== persistentKey && event.key !== null) return;
    const current = readToken("localStorage", persistentKey);
    if (current === token) return;
    token = current;
    mediaToken = undefined;
    usingLegacyStorage = false;
    window.dispatchEvent(new Event("radio-session-changed"));
  });
}

function persistToken() {
  const serialized = JSON.stringify({ origin: server.origin, token });
  try {
    localStorage.setItem(persistentKey, serialized);
    sessionStorage.removeItem(storageKey);
  } catch {
    try {
      sessionStorage.setItem(storageKey, serialized);
    } catch {
      // The token stays in memory if the browser blocks storage.
    }
  }
  usingLegacyStorage = false;
}

export function updateAccess(profile) {
  if (!usesRemoteMedia) return;
  if (typeof profile?.sessionToken === "string" && sessionPattern.test(profile.sessionToken)) {
    token = profile.sessionToken;
    persistToken();
  } else if (usingLegacyStorage && typeof profile?.mediaToken === "string") {
    persistToken();
  }
  if (typeof profile?.mediaToken === "string" && profile.mediaToken !== mediaToken) {
    const changed = Boolean(mediaToken);
    mediaToken = profile.mediaToken;
    if (changed) window.dispatchEvent(new Event("radio-media-access-changed"));
  }
}

export function clearAccess() {
  if (!usesRemoteMedia) return;
  try {
    if (token && readToken("localStorage", persistentKey) === token) localStorage.removeItem(persistentKey);
  } catch {
    // An expired or revoked token will also be rejected on the next visit.
  }
  token = mediaToken = undefined;
  usingLegacyStorage = false;
  try {
    sessionStorage.removeItem(storageKey);
  } catch {
    // The in-memory session was already cleared.
  }
}

export function accessToken() {
  return token;
}

export function serviceFetch(url, options = {}, authenticate = true) {
  const target = new URL(url, server);
  if (!usesRemoteMedia || target.origin !== server.origin) return fetch(target, options);
  const headers = new Headers(options.headers);
  if (authenticate && token) headers.set("Authorization", "Bearer " + token);
  return fetch(target, { ...options, headers, credentials: "omit", redirect: "error" });
}

export function authorizedAudioUrl(url) {
  const target = new URL(url, server);
  if (usesRemoteMedia && mediaToken && target.origin === server.origin &&
      target.pathname.startsWith(mediaUrl("media/radio-local/").pathname)) {
    target.searchParams.set("mediaToken", mediaToken);
  }
  return target;
}
