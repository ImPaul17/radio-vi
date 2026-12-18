import { bindSwipe } from "./controls.js";

const storageKey = "radio-vi-settings";

export function readPreferences() {
  try {
    return JSON.parse(localStorage.getItem(storageKey)) ?? {};
  } catch {
    return {};
  }
}

export function createSettingsControl({ onOpen, onClose, onMove, onSelect, onShuffleChange, onEffectsChange, onController, onAccount, onPromotion, onBack }) {
  const toggle = document.getElementById("settings-toggle");
  const dialog = document.getElementById("settings-dialog");
  const options = document.getElementById("settings-options");
  const guide = document.getElementById("settings-guide");
  const stops = options.querySelectorAll(".settings-stop");
  const selectButton = document.getElementById("settings-select");
  const exit = document.getElementById("settings-exit");
  const toggles = [
    { key: "shuffle", input: document.getElementById("shuffle-enabled"), onChange: onShuffleChange },
    { key: "effects", input: document.getElementById("effects-enabled"), onChange: onEffectsChange },
  ];
  const account = document.getElementById("account-settings");
  const controller = document.getElementById("controller-settings");
  const promotion = document.getElementById("promotion-settings");
  const patchNotes = document.getElementById("patch-notes-link");
  const links = new Map([
    [controller, { label: "Abrir mando móvil", open: onController }],
    [account, { label: "Abrir mi cuenta", open: onAccount }],
    [promotion, { label: "Introducir promoción", open: onPromotion }],
    [patchNotes, { label: "Abrir notas de parche (pestaña nueva)", open: onSelect }],
  ]);
  const choices = [...toggles.map(({ input }) => input), ...links.keys()];
  const preferences = readPreferences();
  let selected = 0;
  options.style.setProperty("--guide-last", choices.length - 1);

  function select(index) {
    selected = index;
    options.style.setProperty("--guide-index", index);
    for (const [position, choice] of choices.entries()) {
      const active = position === index;
      choice.closest(".settings-option").toggleAttribute("data-selected", active);
      stops[position].setAttribute("aria-pressed", String(active));
    }
    const input = choices[index];
    const link = links.get(input);
    if (link) {
      selectButton.setAttribute("aria-label", link.label);
      return;
    }
    const label = document.getElementById(input.getAttribute("aria-labelledby")).textContent.trim().toLowerCase();
    selectButton.setAttribute("aria-label", `${input.checked ? "Desactivar" : "Activar"} ${label}`);
  }

  function confirm() {
    const choice = choices[selected];
    (choice === patchNotes ? patchNotes : selectButton).focus({ preventScroll: true });
    choice.click();
  }

  function moveSelection(direction) {
    const index = Math.max(0, Math.min(choices.length - 1, selected + direction));
    if (index === selected) return;
    select(index);
    selectButton.focus({ preventScroll: true });
    onMove();
  }

  stops.forEach((stop, index) => {
    stop.addEventListener("click", () => moveSelection(index - selected));
  });

  bindSwipe(guide, (x, y) => {
    if (Math.abs(y) >= Math.abs(x)) moveSelection(Math.sign(y));
  }, (distance) => {
    options.classList.toggle("dragging", distance !== null);
    if (distance === null) options.style.removeProperty("--guide-drag-offset");
    else options.style.setProperty("--guide-drag-offset", `${distance}px`);
  });

  for (const [index, { key, input, onChange }] of toggles.entries()) {
    if (typeof preferences[key] === "boolean") input.checked = preferences[key];
    onChange(input.checked);
    input.addEventListener("focus", () => select(index));
    input.addEventListener("change", () => {
      select(index);
      onChange(input.checked);
      const settings = Object.fromEntries(toggles.map(({ key, input }) => [key, input.checked]));
      try {
        localStorage.setItem(storageKey, JSON.stringify(settings));
      } catch {
        // The current session still works when the browser blocks storage.
      }
      onSelect();
    });
  }
  for (const [choice, { open }] of links) {
    const index = choices.indexOf(choice);
    choice.addEventListener("focus", () => select(index));
    choice.addEventListener("click", () => {
      select(index);
      open();
    });
  }

  toggle.addEventListener("click", () => {
    if (dialog.open) return;
    onOpen();
    select(0);
    dialog.showModal();
    toggle.setAttribute("aria-expanded", "true");
    selectButton.focus({ preventScroll: true });
  });
  selectButton.addEventListener("click", confirm);
  function back() {
    if (!onBack()) dialog.close();
  }

  function showSubview(open, button, title) {
    dialog.setAttribute("aria-label", open ? title : "Ajustes");
    button.setAttribute("aria-expanded", String(open));
    options.hidden = exit.hidden = open;
    if (!open) selectButton.focus({ preventScroll: true });
  }

  exit.addEventListener("click", back);
  dialog.addEventListener("cancel", (event) => {
    if (onBack()) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    toggle.setAttribute("aria-expanded", "false");
    toggle.focus({ preventScroll: true });
    onClose();
  });

  return {
    isOpen: () => dialog.open,
    close: () => dialog.close(),
    back,
    confirm,
    moveSelection,
    showStationEditor(open) {
      dialog.toggleAttribute("data-stations-editor", open);
      dialog.setAttribute("aria-label", open ? "Mis emisoras" : "Mi cuenta");
    },
    showAccount: (open) => showSubview(open, account, "Mi cuenta"),
    showPromotion: (open) => showSubview(open, promotion, "Introducir promoción"),
    showController: (open) => showSubview(open, controller, "Mando móvil"),
  };
}
