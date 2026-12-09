// SelectionCardsDialog.test.tsx — Des flashcards depuis une sélection (B8).
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../../../api/client";
import { SELECTION_CARD_QUOTE_MAX_CHARS } from "../../../config/limits";
import { SelectionCardsDialog, selectionQuote } from "./SelectionCardsDialog";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const PASSAGE = "La photosynthèse   transforme l'énergie\nlumineuse en énergie chimique.";

function open(onClose = vi.fn()) {
  render(<SelectionCardsDialog selection={{ docId: 7, page: 3, text: PASSAGE }} onClose={onClose} />);
  return onClose;
}

describe("SelectionCardsDialog", () => {
  afterEach(() => vi.restoreAllMocks());

  it("garde une carte rapide avec son passage et sa page, sans IA", async () => {
    const create = vi.spyOn(api, "createSelectionCards").mockResolvedValue({
      cards: [{ id: 1, front: "Que fait la photosynthèse ?", back: "x", created: true }],
    });
    const propose = vi.spyOn(api, "proposeSelectionCards");
    const onClose = open();
    await userEvent.click(screen.getByRole("button", { name: /carte rapide|quick card/i }));
    const keep = screen.getByRole("button", { name: /garder|keep/i });
    expect(keep).toBeDisabled(); // la question reste à écrire
    await userEvent.type(screen.getByLabelText(/recto|front/i), "Que fait la photosynthèse ?");
    await userEvent.click(keep);
    expect(propose).not.toHaveBeenCalled();
    expect(create).toHaveBeenCalledWith(7, 3, selectionQuote(PASSAGE), [
      { front: "Que fait la photosynthèse ?", back: selectionQuote(PASSAGE) },
    ], false);
    expect(onClose).toHaveBeenCalled();
  });

  it("laisse relire et retoucher les cartes que Clikoda propose", async () => {
    vi.spyOn(api, "proposeSelectionCards").mockResolvedValue({
      cards: [
        { front: "Que stocke le glucose ?", back: "De l'énergie chimique." },
        { front: "Où a-t-elle lieu ?", back: "Dans le chloroplaste." },
      ],
    });
    const create = vi.spyOn(api, "createSelectionCards").mockResolvedValue({ cards: [] });
    open();
    await userEvent.click(screen.getByRole("button", { name: /clikoda propose|clikoda suggests/i }));
    expect(await screen.findByDisplayValue("Que stocke le glucose ?")).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: /retirer cette carte|remove this card/i })[1]);
    await userEvent.click(screen.getByRole("button", { name: /garder|keep/i }));
    expect(create).toHaveBeenCalledWith(7, 3, expect.any(String), [
      { front: "Que stocke le glucose ?", back: "De l'énergie chimique." },
    ], true);
  });

  it("dit quand Clikoda ne propose rien", async () => {
    vi.spyOn(api, "proposeSelectionCards").mockResolvedValue({ cards: [], error: "llm_unavailable" });
    open();
    await userEvent.click(screen.getByRole("button", { name: /clikoda propose|clikoda suggests/i }));
    expect(await screen.findByText(/n'a rien pu proposer|could not suggest/i)).toBeInTheDocument();
  });

  it("coupe le passage à la borne du serveur", () => {
    expect(selectionQuote("a ".repeat(SELECTION_CARD_QUOTE_MAX_CHARS))).toHaveLength(SELECTION_CARD_QUOTE_MAX_CHARS);
    expect(selectionQuote(PASSAGE)).toBe("La photosynthèse transforme l'énergie lumineuse en énergie chimique.");
  });
});
