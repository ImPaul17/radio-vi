export function renderStationName(element, name, stationId) {
  const slashedZeros = stationId === "ph0nk-radi0";
  if (element.textContent === name && element.hasAttribute("data-slashed-zeros") === slashedZeros) return;
  element.toggleAttribute("data-slashed-zeros", slashedZeros);
  if (!slashedZeros) {
    element.textContent = name;
    return;
  }
  element.replaceChildren(...name.split(/(0)/).map((part) => {
    if (part !== "0") return part;
    const zero = document.createElement("span");
    zero.className = "station-slashed-zero";
    zero.textContent = part;
    return zero;
  }));
}
