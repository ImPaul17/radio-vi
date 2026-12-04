import { mediaUrl, usesRemoteMedia } from "./media-url.js";

const storageKey = "radio-vi-server-session";
const server = mediaUrl("");
const sessionPattern = /^[A-Za-z0-9_-]{43}$/;
let token;
let mediaToken;

if (usesRemoteMedia) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    if (saved?.origin === server.origin && sessionPattern.test(saved.token)) token = saved.token;
  } catch {
    // The current page can use its session even if browser storage is disabled.
  }
}

export function updateAccess(profile) {
  if (!usesRemoteMedia) return;
  if (typeof profile?.sessionToken === "string" && sessionPattern.test(profile.sessionToken)) {
    token = profile.sessionToken;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({ origin: server.origin, token }));
    } catch {
      // The token stays in memory for the active page.
    }
  }
  if (typeof profile?.mediaToken === "string" && profile.mediaToken !== mediaToken) {
    const changed = Boolean(mediaToken);
    mediaToken = profile.mediaToken;
    if (changed) window.dispatchEvent(new Event("radio-media-access-changed"));
  }
}

export function clearAccess() {
  if (!usesRemoteMedia) return;
  token = mediaToken = undefined;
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
