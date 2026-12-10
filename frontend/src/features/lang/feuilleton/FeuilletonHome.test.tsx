// FeuilletonHome.test.tsx — L'accueil d'une langue : la mention du modèle local
// et la correction arrivée après sa séance.
//
// La mention Pro est un texte statique : un encart masquable (une fois pour
// toutes, réglage `lang_pro_note_dismissed`), plus une ligne là où le serveur
// dit que la limite se voit (`pro_hints`). Aucun appel réseau autre que l'API locale.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, type PreferencesPayload } from "../../../api/client";
import type { FeuilletonStatus, WritingView } from "../../../api/feuilleton";
import { PRO_EDITION_URL } from "../../../config/links";
import { FeuilletonHome } from "./FeuilletonHome";

function status(extra: Partial<FeuilletonStatus> = {}): FeuilletonStatus {
  return {
    language: "espagnol", flow: "feuilleton", family: "latin", explain_lang: "fr", onboarding_done: true,
    episode_n: 2, next_episode: 3, next_status: "ready", generating: false, bilan_due: false, relecture_due: false,
    sas: true, level: "A1",
    program: { order: 2, size: 270, point: "Saluer" }, words_seen: 40, words_acquired: 3, episodes_played: 2,
    open_run: null, has_placement: true, model: "gemma4:e4b", generation_failures: 0, pro_hints: [],
    background_suspended: false, unseen_writing: null, ...extra,
  };
}

function preferences(dismissed: "true" | "false"): PreferencesPayload {
  return {
    preferences: { theme: "light", density: "comfortable", text_size: "normal", updates_check: "false", tour_done: "true", entry_sas_s: "60", lang_pro_note_dismissed: dismissed , llm_model: "auto", llm_economy: "auto", llm_tiny_note_dismissed: "false", reading_mode: "etude", assistant_submode: "normal"},
    choices: { theme: [], density: [], text_size: [], updates_check: [], tour_done: [], entry_sas_s: [], lang_pro_note_dismissed: [], llm_model: ["auto"], llm_economy: ["auto", "on", "off"], llm_tiny_note_dismissed: [], reading_mode: ["lecture", "etude"], assistant_submode: ["discret", "normal", "coach"] },
    lang: "fr", supported_langs: ["fr", "en"], user: { id: 1, name: "Élève" },
  };
}

const writing: WritingView = {
  id: 9, run_id: 4, status: "ready", text: "Hoy soy cansado.", seen: false, corrected_at: "2026-10-07 18:00:00",
  task: {
    kind: "repondre", prompt: "Réponds à Ana.", speaker: "Ana", use_words: [], use_forms: [],
    length: { min: 15, max: 40, unit: "words" }, bank: [], tier_index: 0, explain_lang: "fr", max_chars: 1200,
  },
  checks: null,
  feedback: {
    verdict: "partial", corrected: "Hoy estoy cansado.", praise: "Belle phrase.",
    errors: [{ original: "soy cansado", correction: "estoy cansado", error_type: "conjugaison", explanation: "Un état : estar." }],
  },
};

/** La séance ouverte par l'accueil, et ce qu'il lui transmet. */
function EpisodeProbe() {
  const state = useLocation().state as { sas?: boolean } | null;
  return <div data-testid="episode">{`sas=${String(state?.sas)}`}</div>;
}

async function renderHome() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/lang"]}>
          <Routes>
            <Route path="/lang" element={<FeuilletonHome language="espagnol" label="Espagnol" rtl={false} />} />
            <Route path="/lang/episode" element={<EpisodeProbe />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  });
}

describe("FeuilletonHome", () => {
  beforeEach(() => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("false"));
    vi.spyOn(api, "setPreferences").mockImplementation(async (patch) => ({
      ...preferences(patch.lang_pro_note_dismissed ? "true" : "false"),
    }));
    vi.spyOn(api, "feuilletonEnsureNext").mockResolvedValue({ relaunched: [], generating: false });
    vi.spyOn(api, "reunionToday").mockResolvedValue({ reunion: null, playable: 0, min_words: 3 });
  });
  afterEach(() => vi.restoreAllMocks());

  it("dit les limites du modèle local, avec un lien vers la section Pro du README, et se masque", async () => {
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    await renderHome();
    const note = await screen.findByRole("complementary");
    expect(note).toHaveTextContent("gemma4:e4b");
    expect(screen.getByRole("link", { name: /version pro|pro edition/i })).toHaveAttribute("href", PRO_EDITION_URL);
    expect(PRO_EDITION_URL).toBe("https://github.com/cyyyp100/meta-capp#editions--local-vs-pro");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /masquer|hide/i })));
    expect(api.setPreferences).toHaveBeenCalledWith({ lang_pro_note_dismissed: true });
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("ne remontre pas l'encart une fois masqué", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    await renderHome();
    await screen.findByText("Espagnol");
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("rappelle la limite là où elle se voit : échecs d'écriture, fin du programme", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(
      status({ next_status: "failed", generation_failures: 2, pro_hints: ["generation", "program_end"] }),
    );
    await renderHome();
    expect(await screen.findByText(/peine à écrire cet épisode|struggling to write/i)).toBeInTheDocument();
    expect(screen.getByText(/tout le programme|whole programme/i)).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /version pro|pro edition/i })).toHaveLength(2);
  });

  it("sur le palier minuscule, l'encart dit ce que CE modèle ne sait pas faire, et se masque à part", async () => {
    // L'encart général a été fermé sur une autre machine : celui du palier
    // minuscule dit quelque chose de neuf, et a sa propre clé.
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ model: "qwen3:1.7b", pro_hints: ["tiny_model"] }));
    await renderHome();
    const note = await screen.findByRole("complementary");
    expect(note).toHaveTextContent("qwen3:1.7b");
    expect(note).toHaveTextContent(/plus petit modèle|smallest model/i);
    expect(screen.getByRole("link", { name: /version pro|pro edition/i })).toHaveAttribute("href", PRO_EDITION_URL);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /masquer|hide/i })));
    expect(api.setPreferences).toHaveBeenCalledWith({ llm_tiny_note_dismissed: true });
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("dit pourquoi l'épisode suivant ne s'écrit pas en mode économe, et où le changer", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(
      status({ next_status: "queued", background_suspended: true }),
    );
    await renderHome();
    expect(await screen.findByText(/mode économe|economy mode/i)).toHaveTextContent(/Clikoda/);
    expect(screen.queryByText(/pas encore prêt|not ready yet/i)).toBeNull();
  });

  it("montre pourquoi « Bibliothèque » est inactive", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(
      status({ next_status: "failed", episodes_played: 0, episode_n: 0, next_episode: 1 }),
    );
    await renderHome();
    const library = await screen.findByRole("button", { name: /^bibliothèque$|^library$/i });
    expect(library).toBeDisabled();
    // Lisiblement inactive : atténuée, et le curseur le dit.
    expect(library).toHaveStyle({ opacity: "0.45", cursor: "not-allowed" });
    expect(library).toHaveAttribute("title", expect.stringMatching(/premier épisode|first episode/i));
  });

  it("« Retrouvailles » reste inactive tant qu'il manque des mots, et dit pourquoi", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    vi.spyOn(api, "reunionToday").mockResolvedValue({ reunion: null, playable: 2, min_words: 3 });
    await renderHome();
    const button = await screen.findByRole("button", { name: /^retrouvailles$|^reunions$/i });
    await act(async () => undefined);
    expect(button).toBeDisabled();
    expect(button).toHaveStyle({ opacity: "0.45", cursor: "not-allowed" });
    expect(button).toHaveAttribute("title", expect.stringMatching(/joue un épisode|play an episode/i));
    expect(api.reunionToday).toHaveBeenCalledWith("espagnol");
  });

  it("« Retrouvailles » dit où en est le défi du jour et s'ouvre à la place de l'accueil", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    const daily = {
      id: 7, language: "espagnol", day: "2026-12-10", family: "latin" as const, rtl: false, status: "playing" as const,
      found: 2, total: 6, attempts: 3,
      words: [{ index: 0, kind: "lexicon" as const, state: "open" as const, size: 4, unit: "letters" as const,
                tries: [], hint: "maison", shown: "", attempts_left: 3 }],
    };
    vi.spyOn(api, "reunionToday").mockResolvedValue({ reunion: daily, playable: null, min_words: 3 });
    const start = vi.spyOn(api, "reunionStart").mockResolvedValue(daily);
    await renderHome();
    const button = await screen.findByRole("button", { name: /retrouvailles · 2\/6|reunions · 2\/6/i });
    expect(button).toBeEnabled();
    await act(async () => fireEvent.click(button));
    expect(start).toHaveBeenCalledWith("espagnol");
    expect(await screen.findByText("maison")).toBeInTheDocument();
    expect(screen.queryByText("Espagnol")).toBeNull();
  });

  it("laisse le serveur choisir la séance : ni « Séance courte » ni « Juste relire »", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    await renderHome();
    const library = await screen.findByRole("button", { name: /^bibliothèque$|^library$/i });
    expect(library).toBeEnabled();
    expect(library).not.toHaveAttribute("title");
    expect(library).toHaveStyle({ cursor: "pointer" });
    expect(screen.queryByRole("button", { name: /séance courte|short session/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /juste relire|just re-read/i })).toBeNull();
  });

  it("après plus de 3 jours sans séance, propose la relecture et dit que l'épisode prêt attend", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ relecture_due: true }));
    await renderHome();
    expect(await screen.findByRole("button", { name: /relire avant l'épisode 3|re-read before episode 3/i })).toBeInTheDocument();
    expect(screen.getByText(/l'épisode 3 est prêt : il t'attend|episode 3 is ready: it waits/i)).toBeInTheDocument();
  });

  it("lance la relecture imposée sans ses sas, une séance d'épisode avec", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    const spy = vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ relecture_due: true, sas: false }));
    await renderHome();
    const relire = await screen.findByRole("button", { name: /relire avant l'épisode 3|re-read before episode 3/i });
    await act(async () => fireEvent.click(relire));
    expect(screen.getByTestId("episode")).toHaveTextContent("sas=false");

    spy.mockResolvedValue(status());
    cleanup();
    await renderHome();
    const episode = await screen.findByRole("button", { name: /épisode 3|episode 3/i });
    await act(async () => fireEvent.click(episode));
    expect(screen.getByTestId("episode")).toHaveTextContent("sas=true");
  });

  it("une séance du jour restée ouverte passe avant la relecture imposée", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ relecture_due: true, open_run: 12 }));
    await renderHome();
    expect(await screen.findByRole("button", { name: /reprendre la séance|resume the session/i })).toBeInTheDocument();
    expect(screen.queryByText(/on relit d'abord|we re-read first/i)).toBeNull();
  });

  it("relance une fois l'épisode suivant qui ne s'écrit pas", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ next_status: "failed", generation_failures: 1 }));
    await renderHome();
    await screen.findByText("Espagnol");
    expect(api.feuilletonEnsureNext).toHaveBeenCalledTimes(1);
    expect(api.feuilletonEnsureNext).toHaveBeenCalledWith("espagnol");
  });

  it("ne relance rien quand l'épisode est prêt ou déjà en cours d'écriture", async () => {
    vi.spyOn(api, "preferences").mockResolvedValue(preferences("true"));
    const statusSpy = vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status());
    await renderHome();
    await screen.findByText("Espagnol");
    statusSpy.mockResolvedValue(status({ next_status: "generating", generating: true }));
    await renderHome();
    expect(await screen.findByText(/en train de s'écrire|being written/i)).toBeInTheDocument();
    expect(api.feuilletonEnsureNext).not.toHaveBeenCalled();
  });

  it("annonce une correction arrivée après la séance, la montre, puis la marque vue", async () => {
    vi.spyOn(api, "feuilletonStatus").mockResolvedValue(status({ unseen_writing: { id: 9, run_id: 4 } }));
    vi.spyOn(api, "feuilletonWriting").mockResolvedValue(writing);
    vi.spyOn(api, "feuilletonWritingSeen").mockResolvedValue({ ok: true });
    await renderHome();
    expect(await screen.findByText(/ta correction est prête|your correction is ready/i)).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /^voir$|^view$/i })));
    expect(await screen.findByText("Hoy estoy cansado.")).toBeInTheDocument();
    expect(screen.getByText("soy cansado", { selector: "mark" })).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /fermer|close/i })));
    expect(api.feuilletonWritingSeen).toHaveBeenCalledWith(9);
  });
});
