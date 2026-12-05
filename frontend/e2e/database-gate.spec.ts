// database-gate.spec.ts — Base refusée par le serveur (B1 : écrite par une
// version plus récente ; B2 : copie d'avant migration impossible). L'écran
// remplace toute l'application, et l'interface n'interroge plus que l'état de
// la base : aucune route, aucun hôte ne part buter sur une API fermée.
//
// L'état est simulé (`page.route`) : la base e2e, elle, sert normalement. Le
// refus côté serveur est couvert par nwol/tests/server/test_version_guard.py.

import { expect, test } from "@playwright/test";

const RELEASES = "https://github.com/cyyyp100/meta-capp/releases/latest";

test.describe("Base refusée", () => {
  test("« Mets à jour Meta-Capp » remplace l'application, sans autre appel d'API", async ({ page }) => {
    await page.route("**/api/health/database", (route) =>
      route.fulfill({ json: { state: "too_new", found: 999, supported: 1, download_url: RELEASES } }),
    );
    const calls: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path.startsWith("/api/")) calls.push(path);
    });
    const errors: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });

    await page.goto("/reader/1");

    await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Mets à jour Meta-Capp|Update Meta-Capp/);
    await expect(page.getByRole("link", { name: /Télécharger|Download/ })).toHaveAttribute("href", RELEASES);
    await expect(page.getByRole("navigation")).toHaveCount(0);
    expect(calls).toEqual(["/api/health/database"]);
    // Une violation de la CSP s'écrit en erreur dans la console.
    expect(errors).toEqual([]);
  });

  test("une copie impossible avant migration a son propre écran", async ({ page }) => {
    await page.route("**/api/health/database", (route) => route.fulfill({ json: { state: "backup_failed" } }));
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      /Meta-Capp n'a pas pu mettre tes données à l'abri|Meta-Capp could not back up your data/,
    );
    await expect(page.getByRole("link")).toHaveCount(0);
  });
});
