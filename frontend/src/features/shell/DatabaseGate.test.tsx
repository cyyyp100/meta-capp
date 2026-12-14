// DatabaseGate.test.tsx — Une base refusée (écrite par une version plus
// récente de Meta-Capp, B1) remplace toute l'application par un écran qui dit
// quoi faire. Une base qui sert, ou un état illisible, laisse l'application
// se monter comme avant.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import type { DatabaseState } from "@/api/types";

import { useLangStore } from "../../i18n";
import { DatabaseGate } from "./DatabaseGate";

const RELEASES = "https://github.com/cyyyp100/meta-capp/releases/latest";

function renderGate() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <DatabaseGate>
        <p>application</p>
      </DatabaseGate>
    </QueryClientProvider>,
  );
}

describe("DatabaseGate", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useLangStore.setState({ lang: "fr" });
  });

  it("monte l'application sur une base qui sert", async () => {
    vi.spyOn(api, "databaseState").mockResolvedValue({ state: "ok" });
    renderGate();
    expect(await screen.findByText("application")).toBeInTheDocument();
  });

  it("monte l'application si l'état ne se lit pas : le serveur reste seul juge", async () => {
    vi.spyOn(api, "databaseState").mockRejectedValue(new Error("404 Not Found"));
    renderGate();
    expect(await screen.findByText("application")).toBeInTheDocument();
  });

  it("remplace l'application par « Mets à jour Meta-Capp » sur une base trop récente", async () => {
    const state: DatabaseState = { state: "too_new", found: 48, supported: 47, download_url: RELEASES };
    vi.spyOn(api, "databaseState").mockResolvedValue(state);
    renderGate();

    expect(await screen.findByRole("heading", { name: "Mets à jour Meta-Capp" })).toBeInTheDocument();
    expect(screen.queryByText("application")).not.toBeInTheDocument();
    const download = screen.getByRole("link", { name: /Télécharger la dernière version/ });
    expect(download).toHaveAttribute("href", RELEASES);
    expect(download).toHaveAttribute("target", "_blank");
    expect(screen.getByText(/données en version 48.*jusqu'à la version 47/)).toBeInTheDocument();
    // Revenir exprès à une version plus ancienne : la FAQ, dans la langue de l'interface.
    expect(screen.getByRole("link", { name: /Comment faire/ })).toHaveAttribute(
      "href",
      "https://github.com/cyyyp100/meta-capp/blob/main/README.fr.md#revenir-à-une-version-précédente",
    );
  });

  it("parle anglais si l'interface est en anglais", async () => {
    useLangStore.setState({ lang: "en" });
    vi.spyOn(api, "databaseState").mockResolvedValue({
      state: "too_new", found: 48, supported: 47, download_url: RELEASES,
    });
    renderGate();
    expect(await screen.findByRole("heading", { name: "Update Meta-Capp" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download the latest version/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /How to do it/ })).toHaveAttribute(
      "href",
      "https://github.com/cyyyp100/meta-capp#going-back-to-an-earlier-version",
    );
  });

  it("dit qu'une copie impossible a empêché la mise à jour des données, sans rien toucher", async () => {
    vi.spyOn(api, "databaseState").mockResolvedValue({ state: "backup_failed" });
    renderGate();
    expect(
      await screen.findByRole("heading", { name: "Meta-Capp n'a pas pu mettre tes données à l'abri" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/rien n'a été modifié/)).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText("application")).not.toBeInTheDocument();
  });

  it("dit qu'une restauration s'est arrêtée en chemin, sans prétendre que rien n'a changé", async () => {
    vi.spyOn(api, "databaseState").mockResolvedValue({ state: "restore_unfinished" });
    renderGate();
    expect(await screen.findByRole("heading", { name: "La restauration ne s'est pas terminée" })).toBeInTheDocument();
    expect(screen.queryByText(/rien n'a été modifié/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Comment faire/ })).toHaveAttribute(
      "href",
      "https://github.com/cyyyp100/meta-capp/blob/main/README.fr.md#revenir-à-une-version-précédente",
    );
    expect(screen.queryByText("application")).not.toBeInTheDocument();
  });

  it("dit que rien n'a été touché pour un refus d'une autre nature", async () => {
    vi.spyOn(api, "databaseState").mockResolvedValue({ state: "unavailable" });
    renderGate();
    expect(await screen.findByRole("heading", { name: "Meta-Capp ne peut pas ouvrir tes données" })).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText("application")).not.toBeInTheDocument();
  });
});
