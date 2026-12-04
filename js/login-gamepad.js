import { wireControls } from "./controls.js";

export function wireLoginGamepad(form, keypad) {
  const back = form.querySelector("#login-pin-back");
  const continueButton = form.querySelector("#login-continue");

  return wireControls({
    getContext: () => form.dataset.loginStep,
    isActive: () => !form.closest("[hidden]"),
    keyboard: false,
    gridNavigation: true,
    onGamepadChange(connected) {
      if (!connected) keypad.clearGamepadFocus();
    },
    onAction(action) {
      if (form.dataset.loginStep === "username") {
        if (action === "cross") continueButton.click();
        return;
      }
      if (back.matches(":disabled")) return;
      if (action === "exitMenu") back.click();
      else keypad.handleGamepad(action);
    },
  });
}
