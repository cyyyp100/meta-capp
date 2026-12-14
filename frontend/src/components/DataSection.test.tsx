// DataSection.test.tsx — Restaurer une sauvegarde venue d'une version plus
// récente de Meta-Capp est refusé par le serveur (B1) : l'interface le dit tel
// quel, au lieu de parler d'un fichier invalide.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/components/ui/confirm";

import { api, ApiError } from "../api/client";
import { queryClient } from "../api/queryClient";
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

  it("dit qu'une sauvegarde désigne des fichiers que l'appli n'ouvrirait pas", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("refus", 400, "backup_unsafe_path"));
    const error = vi.spyOn(toast, "error").mockImplementation(() => 0);
    await restore(new File(["SQLite format 3"], "piegee.db"));
    await waitFor(() =>
      expect(error).toHaveBeenCalledWith(
        "Cette sauvegarde désigne des fichiers que Meta-Capp n'ouvrirait pas : un chemin incomplet, ou un fichier qui n'est ni un PDF ni un fichier de code. Rien n'a été restauré.",
      ),
    );
  });

  it("fait relire l'état de la base quand une restauration s'est arrêtée en chemin", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("refus", 400, "backup_not_recovered"));
    vi.spyOn(toast, "error").mockImplementation(() => 0);
    const invalidate = vi.spyOn(queryClient, "invalidateQueries").mockResolvedValue(undefined);
    await restore(new File(["SQLite format 3"], "sauvegarde.db"));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["database-state"] }));
  });

  it("ne fait rien relire pour un refus qui laisse la base intacte", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("refus", 400, "backup_failed"));
    const error = vi.spyOn(toast, "error").mockImplementation(() => 0);
    const invalidate = vi.spyOn(queryClient, "invalidateQueries").mockResolvedValue(undefined);
    await restore(new File(["SQLite format 3"], "sauvegarde.db"));
    await waitFor(() => expect(error).toHaveBeenCalled());
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("dit qu'une restauration ratée a laissé les données telles quelles", async () => {
    vi.spyOn(api, "importDb").mockRejectedValue(new ApiError("refus", 400, "backup_failed"));
    const error = vi.spyOn(toast, "error").mockImplementation(() => 0);
    await restore(new File(["SQLite format 3"], "sauvegarde.db"));
    await waitFor(() =>
      expect(error).toHaveBeenCalledWith("La restauration n'a pas abouti : tes données n'ont pas changé."),
    );
  });

  it("dit combien de documents d'un partage réseau sont à rouvrir", async () => {
    vi.spyOn(api, "importDb").mockResolvedValue({ restored: true, unverified_documents: 2 });
    vi.spyOn(toast, "success").mockImplementation(() => 0);
    const info = vi.spyOn(toast, "info").mockImplementation(() => 0);
    await restore(new File(["SQLite format 3"], "sauvegarde.db"));
    await waitFor(() =>
      expect(info).toHaveBeenCalledWith(
        "2 document(s) de cette sauvegarde sont sur un partage réseau : Meta-Capp ne les ouvre plus de lui-même. Pour les retrouver, rouvre-les par Fichier ▸ Ouvrir un document… (dans un navigateur : « Importer » sur l'accueil).",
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
