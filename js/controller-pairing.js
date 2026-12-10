import { createHostController } from "./controller-client.js";
import { QrCode } from "./qrcodegen.js";

const messages = {
  connecting: "Generando el código…",
  waiting: "Escanea el código con la cámara del móvil.",
  connected: "Mando conectado.",
  disconnected: "Se perdió la conexión. Vuelve a abrir el mando en el móvil para recuperarla.",
  closed: "Mando desconectado.",
  error: "No se pudo completar el emparejamiento.",
};

function drawCode(canvas, url) {
  const code = QrCode.encodeText(url.href, QrCode.Ecc.MEDIUM);
  const margin = 4;
  const cell = 5;
  canvas.width = canvas.height = (code.size + 2 * margin) * cell;
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = "#000";
  for (let y = 0; y < code.size; y++) {
    for (let x = 0; x < code.size; x++) {
      if (code.getModule(x, y)) context.fillRect((x + margin) * cell, (y + margin) * cell, cell, cell);
    }
  }
}

export function createControllerPairing({ relay, getScene, accountPairing, onViewChange, onPaired, onPress }) {
  const panel = document.getElementById("controller-pairing");
  const hint = document.getElementById("controller-pairing-status");
  const canvas = document.getElementById("controller-qr");
  const link = document.getElementById("controller-link");
  const back = document.getElementById("controller-back");
  const retry = document.getElementById("controller-retry");
  const disconnect = document.getElementById("controller-disconnect");
  const frames = [];
  const pad = {
    index: -1, mapping: "standard", connected: true, axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false })),
  };
  let state = "closed";
  let paired = false;
  let hasCode = false;
  let attempt = 0;
  let listeningForAccount = false;
  let reconnectTimer;
  let notifyGamepad;

  function render() {
    hint.textContent = messages[state];
    canvas.hidden = link.hidden = state !== "waiting" || !hasCode;
    disconnect.hidden = !paired || state === "closed" || state === "error";
    retry.hidden = state !== "error" && state !== "closed";
  }

  function clearFrames() {
    frames.length = 0;
    pad.inputTime = undefined;
    pad.axes.fill(0);
    for (const button of pad.buttons) button.pressed = false;
    notifyGamepad?.();
  }

  const host = createHostController({
    relay,
    accountPairing,
    getScene,
    onStatus(next) {
      state = next;
      if (state !== "connected") clearFrames();
      if (state === "connected" && !paired) {
        paired = true;
        link.removeAttribute("href");
        hasCode = false;
        onPaired();
      }
      if (state === "error") scheduleReconnect();
      render();
    },
    onFrame(frame) {
      if (state !== "connected" || document.hidden) return;
      // Preserve quick taps when a single poll returns both the press and release.
      if (frames.length >= 96) frames.shift();
      frames.push(frame);
      notifyGamepad?.();
    },
  });

  function endSession() {
    attempt++;
    paired = false;
    hasCode = false;
    link.removeAttribute("href");
    void host.close();
    clearFrames();
  }

  async function begin() {
    clearTimeout(reconnectTimer);
    reconnectTimer = undefined;
    endSession();
    const request = attempt;
    try {
      const url = await host.start();
      if (request !== attempt || paired) return;
      const scene = getScene();
      if (scene) url.searchParams.set("scene", scene);
      drawCode(canvas, url);
      link.href = url.href;
      hasCode = true;
    } catch {
      if (request !== attempt) return;
      endSession();
      state = "error";
      scheduleReconnect();
    }
    render();
  }

  function reconnectIfIdle() {
    if (listeningForAccount && !document.hidden && (state === "closed" || state === "error")) void begin();
  }

  function scheduleReconnect() {
    if (!listeningForAccount || reconnectTimer !== undefined) return;
    reconnectTimer = setTimeout(() => {
      reconnectTimer = undefined;
      reconnectIfIdle();
    }, 5000);
  }

  function closeView() {
    if (panel.hidden) return false;
    panel.hidden = true;
    onViewChange(false);
    if (!paired && !listeningForAccount) endSession();
    return true;
  }

  back.addEventListener("click", closeView);
  link.addEventListener("click", onPress);
  retry.addEventListener("click", () => {
    onPress();
    void begin();
  });
  disconnect.addEventListener("click", () => {
    onPress();
    if (listeningForAccount) void begin();
    else endSession();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clearFrames();
    else reconnectIfIdle();
  });
  window.addEventListener("pageshow", ({ persisted }) => {
    if (persisted) reconnectIfIdle();
  });

  return {
    listenForAccount() {
      if (!accountPairing) return;
      listeningForAccount = true;
      reconnectIfIdle();
    },
    open() {
      if (!panel.hidden) return;
      panel.hidden = false;
      onViewChange(true);
      render();
      if (state === "closed" || state === "error") void begin();
    },
    isOpen: () => !panel.hidden,
    closeView,
    activateFocus() {
      if (panel.hidden) return;
      const focused = document.activeElement?.closest("button, a[href]");
      const active = focused && panel.contains(focused) && !focused.closest("[hidden]") && !focused.disabled;
      (active ? focused : back).click();
    },
    nextGamepad() {
      if (state !== "connected") return undefined;
      const frame = frames.shift();
      if (frame) {
        pad.inputTime = frame.inputTime;
        pad.axes = frame.axes;
        for (const [index, button] of pad.buttons.entries()) button.pressed = frame.buttons[index];
      }
      return pad;
    },
    subscribeGamepad(listener) {
      notifyGamepad = listener;
      return () => { notifyGamepad = undefined; };
    },
  };
}
