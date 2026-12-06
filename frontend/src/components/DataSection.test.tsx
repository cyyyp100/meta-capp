// DataSection.test.tsx — Restaurer une sauvegarde venue d'une version plus
// récente de Meta-Capp est refusé par le serveur (B1) : l'interface le dit tel
// quel, au lieu de parler d'un fichier invalide.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/components/ui/confirm";

import { api, ApiError } from "../api/client";
import { useLangStore } from "../i18n";
import { DataSection } from "./DataSection";

async function restore(file: File) {
  const { container } = render(
    <ConfirmProvider>
      <DataSection />
    </ConfirmProvider>,
  );
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
  fireEvent.change(input, { target: { files: [file] } });
  await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));
}

describe("DataSection — restauration", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useLangStore.setState({ lang: "fr" });
  });

  it("dit qu'une sauvegarde plus récente demande une mise à jour", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("trop récente", 409, "backup_too_new"));
    const error = vi.spyOn(toast, "error").mockImplementation(() => 0);
    await restore(new File(["SQLite format 3"], "sauvegarde.db"));
    await waitFor(() =>
      expect(error).toHaveBeenCalledWith(
        "Cette sauvegarde vient d'une version plus récente de Meta-Capp. Mets à jour Meta-Capp pour la restaurer.",
      ),
    );
  });

  it("garde le message d'un fichier invalide pour les autres refus", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("Sauvegarde corrompue", 400));
    const error = vi.spyOn(toast, "error").mockImplementation(() => 0);
    await restore(new File(["n'importe quoi"], "autre.db"));
    await waitFor(() =>
      expect(error).toHaveBeenCalledWith(
        "Restauration impossible : le fichier n'est pas une sauvegarde Meta-Capp valide.",
      ),
    );
  });
});
