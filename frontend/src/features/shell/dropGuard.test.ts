// dropGuard.test.ts — B4 : un fichier ou un lien déposé hors d'une zone prévue
// n'ouvre rien (le moteur en aurait fait une navigation dans la fenêtre native).
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { installDropGuard } from "./dropGuard";

/** jsdom n'a pas de DragEvent : un Event annulable muni d'un faux DataTransfer. */
function drag(type: "dragover" | "drop", target: EventTarget, types: string[]) {
  const event = new Event(type, { bubbles: true, cancelable: true }) as DragEvent;
  const dataTransfer = { types, dropEffect: "copy" };
  Object.defineProperty(event, "dataTransfer", { value: dataTransfer });
  target.dispatchEvent(event);
  return { event, dataTransfer };
}

describe("installDropGuard", () => {
  let uninstall: () => void;
  let zone: HTMLDivElement;

  beforeEach(() => {
    uninstall = installDropGuard();
    zone = document.createElement("div");
    document.body.appendChild(zone);
  });

  afterEach(() => {
    uninstall();
    document.body.innerHTML = "";
  });

  it.each([
    ["un fichier", ["Files"]],
    ["un lien glissé", ["text/uri-list", "text/plain"]],
  ])("refuse %s déposé hors d'une zone prévue", (_cas, types) => {
    const over = drag("dragover", zone, types);
    expect(over.event.defaultPrevented).toBe(true);
    expect(over.dataTransfer.dropEffect).toBe("none");
    expect(drag("drop", zone, types).event.defaultPrevented).toBe(true);
  });

  it("laisse une zone de l'appli prendre ses propres dépôts", () => {
    zone.addEventListener("dragover", (e) => {
      e.preventDefault();
      (e as DragEvent).dataTransfer!.dropEffect = "move";
    });
    const over = drag("dragover", zone, ["application/x-metacapp-doc"]);
    expect(over.dataTransfer.dropEffect).toBe("move");
  });

  it("laisse glisser du texte dans un champ de saisie, jamais un fichier", () => {
    const input = document.createElement("textarea");
    zone.appendChild(input);
    expect(drag("dragover", input, ["text/plain"]).event.defaultPrevented).toBe(false);
    expect(drag("drop", input, ["text/plain"]).event.defaultPrevented).toBe(false);
    expect(drag("drop", input, ["Files"]).event.defaultPrevented).toBe(true);
  });

  it("se retire proprement", () => {
    uninstall();
    expect(drag("drop", zone, ["Files"]).event.defaultPrevented).toBe(false);
    uninstall = installDropGuard();
  });
});
