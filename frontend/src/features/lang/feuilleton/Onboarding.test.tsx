// Onboarding.test.tsx — Les centres d'intérêt de l'accueil d'une langue (B9).
//
// Un mot-clé tapé puis Entrée devient une pastille, en tête et déjà
// sélectionnée. Pas de doublon, ni avec les centres proposés ni entre mots-clés,
// sans tenir compte de la casse ni des accents. Jamais plus que le plafond.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../../../api/client";
import { LANG_INTEREST_MAX_CHARS, LANG_INTERESTS_MAX } from "../../../config/limits";
import { useLangStore } from "../../../i18n";
import { interestKey, interestsToSend, Onboarding } from "./Onboarding";

async function openInterests() {
  useLangStore.setState({ lang: "fr" });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Onboarding language="espagnol" label="espagnol" rtl={false} onStart={vi.fn()} />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "Continuer" }));
  return screen.getByRole("textbox", { name: /mot-clé/i });
}

describe("Onboarding — centres d'intérêt", () => {
  afterEach(() => vi.restoreAllMocks());

  it("ajoute un mot-clé en tête, sélectionné, sans doublon", async () => {
    const send = vi.spyOn(api, "feuilletonOnboarding").mockResolvedValue({ ok: true, next: "zero" });
    const input = await openInterests();
    await userEvent.type(input, "Échecs{Enter}");
    await userEvent.type(input, "jeux vidéo{Enter}");
    await userEvent.type(input, "echecs{Enter}"); // même mot, sans accent : pas de doublon
    await userEvent.type(input, "CUISINE{Enter}"); // un centre proposé : il est sélectionné
    expect(input).toHaveValue("");
    const selected = screen.getAllByRole("button", { pressed: true }).map((b) => b.textContent);
    expect(new Set(selected)).toEqual(new Set(["jeux vidéo", "Échecs", "Cuisine"]));
    expect(screen.getAllByRole("button", { name: /échecs/i })).toHaveLength(1);
    const pressed = screen.getAllByRole("button").filter((b) => b.getAttribute("aria-pressed") !== null);
    expect(pressed[0]).toHaveTextContent("Échecs");
    expect(pressed[0]).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: /jamais/i }));
    expect(send).toHaveBeenCalledWith("espagnol", ["Échecs", "jeux vidéo", "Cuisine"], false);
  });

  it("n'envoie jamais plus que le plafond, ni de mot trop long", () => {
    const many = Array.from({ length: LANG_INTERESTS_MAX + 3 }, (_, i) => `thème ${i}`);
    expect(interestsToSend(many)).toHaveLength(LANG_INTERESTS_MAX);
    expect(interestsToSend(["x".repeat(100)])[0]).toHaveLength(LANG_INTEREST_MAX_CHARS);
    expect(interestsToSend(["Cinéma", "cinema", " CINÉMA "])).toEqual(["Cinéma"]);
    expect(interestKey("  Été  Indien ")).toBe("ete indien");
  });
});
