// ShareDialog.test.tsx — Partager une carte (D6) : aperçu exact, enregistrement, dossier.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { useLangStore } from "@/i18n";

import { ShareDialog } from "./ShareDialog";

describe("ShareDialog", () => {
  afterEach(() => vi.restoreAllMocks());

  it("montre l'aperçu, enregistre, puis n'affiche que le fichier écrit", async () => {
    useLangStore.setState({ lang: "fr" });
    const rendered = vi.spyOn(api, "shareRender").mockResolvedValue({
      data_uri: "data:image/png;base64,iVBORw0KGgo=",
      text: "Un échange avec Clikoda",
      title: "Un échange avec Clikoda",
    });
    const saved = vi.spyOn(api, "shareSave").mockResolvedValue({ name: "un-echange-avec-clikoda.png", token: "jeton-1234" });
    const reveal = vi.spyOn(api, "shareReveal").mockResolvedValue({ revealed: true });
    render(<ShareDialog kind="exchange" payload={{ question: "Q ?", answer: "R." }} />);
    await userEvent.click(screen.getByRole("button", { name: /partager|share/i }));
    expect(await screen.findByRole("img", { name: "Un échange avec Clikoda" })).toHaveAttribute(
      "src",
      "data:image/png;base64,iVBORw0KGgo=",
    );
    expect(rendered).toHaveBeenCalledWith("exchange", { question: "Q ?", answer: "R." });
    await userEvent.click(screen.getByRole("button", { name: /enregistrer en pdf|save as pdf/i }));
    expect(saved).toHaveBeenCalledWith("exchange", { question: "Q ?", answer: "R." }, "pdf");
    expect(await screen.findByText(/un-echange-avec-clikoda\.png/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /afficher dans le dossier|show in folder/i }));
    expect(reveal).toHaveBeenCalledWith("jeton-1234");
  });

  it("copie l'image sans fetch : la CSP (connect-src 'self') refuserait data:", async () => {
    useLangStore.setState({ lang: "fr" });
    vi.spyOn(api, "shareRender").mockResolvedValue({
      data_uri: "data:image/png;base64,iVBORw0KGgo=",
      text: "Un échange avec Clikoda",
      title: "Un échange avec Clikoda",
    });
    const fetchSpy = vi.fn(() => Promise.reject(new TypeError("Refused to connect (CSP)")));
    vi.stubGlobal("fetch", fetchSpy);
    const write = vi.fn((_items: unknown[]) => Promise.resolve());
    vi.stubGlobal("ClipboardItem", class {
      constructor(public items: Record<string, Blob>) {}
    });
    Object.defineProperty(navigator, "clipboard", { value: { write, writeText: vi.fn() }, configurable: true });
    try {
      render(<ShareDialog kind="exchange" payload={{ question: "Q ?", answer: "R." }} />);
      await userEvent.click(screen.getByRole("button", { name: /partager|share/i }));
      await screen.findByRole("img", { name: "Un échange avec Clikoda" });
      await userEvent.click(screen.getByRole("button", { name: /copier l'image|copy image/i }));
      expect(await screen.findByText("Image copiée.")).toBeInTheDocument();
      expect(fetchSpy).not.toHaveBeenCalled();
      const item = write.mock.calls[0][0][0] as { items: Record<string, Blob> };
      const png = item.items["image/png"];
      expect(png.type).toBe("image/png");
      expect(png.size).toBe(8); // les 8 octets de la signature PNG
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
