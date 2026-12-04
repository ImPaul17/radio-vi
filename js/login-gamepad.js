import { wireControls } from "./controls.js";

const columns = 3;
const direction = {
  left: [0, -1],
  right: [0, 1],
  up: [-1, 0],
  down: [1, 0],
};

export function wireLoginGamepad(form) {
  const keys = Array.from(form.querySelectorAll(".radio-pin-key"));
  const rowCount = keys.length / columns;
  const formatSwitch = form.querySelector("#login-pin-format-switch");
  const back = form.querySelector("#login-pin-back");
  const continueButton = form.querySelector("#login-continue");
  const clearHighlight = () => form.removeAttribute("data-gamepad-input");
  form.addEventListener("pointerdown", clearHighlight);
  form.addEventListener("keydown", clearHighlight);

  function focus(key) {
    form.setAttribute("data-gamepad-input", "");
    key.focus();
  }

  const stop = wireControls({
    getContext: () => form.dataset.loginStep,
    isActive: () => !form.closest("[hidden]"),
    keyboard: false,
    gridNavigation: true,
    onGamepadChange(connected) {
      if (!connected) clearHighlight();
    },
    onAction(action) {
      if (form.dataset.loginStep === "username") {
        if (action === "cross") continueButton.click();
        return;
      }
      if (back.matches(":disabled")) return;
      if (action === "exitMenu") {
        back.click();
        return;
      }

      const focusableSwitch = formatSwitch && !formatSwitch.hidden && !formatSwitch.matches(":disabled");
      const target = document.activeElement;
      const inFormat = focusableSwitch && target === formatSwitch;
      const index = Math.max(keys.indexOf(target), 0);
      if (action === "cross") {
        const key = inFormat ? formatSwitch : keys[index];
        focus(key);
        key.click();
        return;
      }

      const move = direction[action];
      if (!move) return;
      const [rowDelta, colDelta] = move;
      const row = inFormat ? rowCount : Math.floor(index / columns);
      const col = inFormat ? 1 : index % columns;
      const nextRow = row + rowDelta;
      if (nextRow < 0 || nextRow > rowCount) return;
      if (nextRow === rowCount) {
        if (rowDelta > 0 && focusableSwitch) focus(formatSwitch);
        return;
      }
      if (colDelta) {
        for (let nextCol = col + colDelta; nextCol >= 0 && nextCol < columns; nextCol += colDelta) {
          const key = keys[nextRow * columns + nextCol];
          if (!key.matches(":disabled")) {
            focus(key);
            break;
          }
        }
        return;
      }

      const rowKeys = keys.slice(nextRow * columns, (nextRow + 1) * columns);
      const closest = rowKeys.reduce((best, key, keyCol) => {
        if (key.matches(":disabled")) return best;
        const distance = Math.abs(keyCol - col);
        return !best || distance < best.distance ? { key, distance } : best;
      }, null);
      if (closest) focus(closest.key);
    },
  });

  return () => {
    stop();
    clearHighlight();
    form.removeEventListener("pointerdown", clearHighlight);
    form.removeEventListener("keydown", clearHighlight);
  };
}
