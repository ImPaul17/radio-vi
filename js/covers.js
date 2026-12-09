import { stations } from "./catalog.js";
import stationShelves from "./station-shelves.js";

const catalogue = new Map(stations.map((station) => [station.id, station]));
const withCovers = stationShelves.map((station) => ({ ...catalogue.get(station.id), ...station }));

export const radioShelf = withCovers.filter(({ section }) => section === "radio");
export const extraRadioShelf = withCovers.filter(({ section }) => section === "extra");
export const demandShelf = withCovers.filter(({ section }) => section === "demand");
