// PdfPage.test.tsx — Une page du lecteur ne porte son image que près de la vue.
//
// Chaque page portait la sienne en `loading="lazy"`, que WebKit (pywebview
// sous macOS et Linux) ignore dans le conteneur qui défile : un manuel de 615
// pages en demandait 615 à l'ouverture, et la page à l'écran attendait son
// tour une dizaine de secondes. C'est le lecteur qui dit quelles pages sont
// proches (`near`) ; les autres restent des feuilles vides, à la bonne taille.
import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PageWord } from "../../api/types";
import { useLangStore } from "../../i18n";
import { PdfPage } from "./PdfPage";

const WORDS: PageWord[] = [[72, 72, 140, 84, "Bonjour"]];

function props(overrides: Partial<Parameters<typeof PdfPage>[0]> = {}) {
  return {
    docId: 7,
    page: 3,
    width: 600,
    widthPts: 595,
    heightPts: 842,
    renderZoom: 2,
    near: true,
    contentHash: "abc",
    dimmed: false,
    lastPosition: false,
    bookmarked: false,
    zoneRect: null,
    saved: [],
    demo: false,
    onEditHighlight: () => {},
    ...overrides,
  };
}

describe("PdfPage", () => {
  beforeEach(() => useLangStore.setState({ lang: "fr" }));
  afterEach(() => vi.unstubAllGlobals());

  it("près de la vue, charge son image sans attendre, et pose son calque de texte", () => {
    const { container } = render(<PdfPage {...props({ words: WORDS })} />);

    const img = container.querySelector("img");
    expect(img).toHaveAttribute("src", expect.stringContaining("/doc/7/page/3.png?zoom=2"));
    // Paresseuse, elle dépendrait du moteur : WebKit chargerait tout, toujours.
    expect(img).not.toHaveAttribute("loading", "lazy");
    expect(container.querySelector("[data-textlayer]")).not.toBeNull();
  });

  it("loin de la vue, reste une feuille vide à la taille de la page", () => {
    const { container } = render(<PdfPage {...props({ near: false, words: WORDS })} />);

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[data-textlayer]")).toBeNull();
    const sheet = container.querySelector<HTMLElement>("[data-page='3']");
    expect(sheet?.style.width).toBe("600px");
    expect(sheet?.style.aspectRatio).toBe("595 / 842");
  });

  it("au zoom, une page éloignée ne précharge rien : elle prendra la bonne résolution en s'approchant", () => {
    const preload = vi.fn();
    vi.stubGlobal("Image", preload);
    const { container, rerender } = render(<PdfPage {...props({ near: false })} />);

    rerender(<PdfPage {...props({ near: false, renderZoom: 3 })} />);
    expect(preload).not.toHaveBeenCalled();

    rerender(<PdfPage {...props({ near: true, renderZoom: 3 })} />);
    expect(container.querySelector("img")).toHaveAttribute("src", expect.stringContaining("page/3.png?zoom=3"));
    expect(preload).not.toHaveBeenCalled();
  });

  it("s'éloignant, rend son image : la mémoire suit la vue, pas ce qui a été lu", () => {
    const { container, rerender } = render(<PdfPage {...props({ words: WORDS })} />);
    expect(container.querySelector("img")).not.toBeNull();

    rerender(<PdfPage {...props({ near: false, words: WORDS })} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[data-textlayer]")).toBeNull();
  });
});
