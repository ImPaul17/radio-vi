export function createPromotionPanel({ onViewChange, onRedeem, onUnlock, onMove, onSelect }) {
  const form = document.getElementById("promotion-form");
  const code = document.getElementById("promotion-code");
  const status = document.getElementById("promotion-status");
  const submit = document.getElementById("promotion-submit");
  const back = document.getElementById("promotion-back");
  const choices = [code, submit, back];
  let view = 0;

  function show(open) {
    view++;
    submit.disabled = code.readOnly = false;
    form.hidden = !open;
    form.reset();
    status.textContent = "";
    code.removeAttribute("aria-invalid");
    onViewChange(open);
    if (open) code.focus();
  }

  function invalid(message) {
    status.textContent = message;
    code.setAttribute("aria-invalid", "true");
    code.focus();
    code.select();
  }

  code.addEventListener("input", () => {
    code.removeAttribute("aria-invalid");
    status.textContent = "";
  });
  function moveFocus(direction) {
    const current = choices.indexOf(document.activeElement);
    const next = choices[current + direction];
    if (!next || next.disabled) return;
    next.focus();
    onMove();
  }
  form.addEventListener("keydown", (event) => {
    if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    moveFocus(event.key === "ArrowUp" ? -1 : 1);
  });
  back.addEventListener("click", () => show(false));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    onSelect();
    const value = code.value.trim();
    if (value.length < 3 || value.length > 18) return invalid("Usa entre 3 y 18 caracteres.");
    const submittedView = view;
    submit.disabled = code.readOnly = true;
    status.textContent = "Comprobando…";
    try {
      const { alreadyUnlocked } = await onRedeem(value);
      if (view !== submittedView) return;
      if (alreadyUnlocked) {
        status.textContent = "Ya has canjeado esta promoción.";
      } else {
        show(false);
        onUnlock();
      }
    } catch (error) {
      if (view !== submittedView) return;
      if (error.status === 404 || error.status === 400) invalid("Código no válido. Revísalo e inténtalo de nuevo.");
      else status.textContent = "No se pudo comprobar el código. Vuelve a intentarlo.";
    } finally {
      if (view === submittedView) submit.disabled = code.readOnly = false;
    }
  });

  return {
    isOpen: () => !form.hidden,
    open: () => show(true),
    close: () => show(false),
    moveFocus,
    activateFocus() {
      (document.activeElement === back ? back : submit).click();
    },
  };
}
