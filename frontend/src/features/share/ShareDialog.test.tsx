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
});
