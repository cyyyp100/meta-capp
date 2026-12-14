// Reunion.test.tsx — « Retrouvailles », le défi de vocabulaire du jour (lot J).
//
// L'écran rend ce que décide le serveur : un mot à la fois, son indice, ce qui
// en est dévoilé, puis sa réponse une fois retrouvé ou perdu. Il n'a jamais la
// réponse d'un mot ouvert.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "../../../api/client";
import type { ReunionView, ReunionWord } from "../../../api/feuilleton";
import { LANG_REUNION_ANSWER_MAX_CHARS } from "../../../config/limits";
import { Reunion } from "./Reunion";

function word(extra: Partial<ReunionWord> = {}): ReunionWord {
  return {
    index: 0, kind: "lexicon", state: "open", size: 4, unit: "letters", tries: [], hint: "maison", shown: "",
    attempts_left: 3, ...extra,
  };
}

function view(words: ReunionWord[], extra: Partial<ReunionView> = {}): ReunionView {
  return {
    id: 7, language: "espagnol", day: "2026-12-10", family: "latin", rtl: false,
    status: words.every((w) => w.state !== "open") ? "done" : "playing",
    found: words.filter((w) => w.state === "found").length, total: words.length, attempts: 3, words, ...extra,
  };
}

async function renderReunion(onClose = () => {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <QueryClientProvider client={client}>
        <Reunion language="espagnol" onClose={onClose} />
      </QueryClientProvider>,
    );
  });
  await waitFor(() => expect(screen.queryByText(/chargement|loading/i)).toBeNull());
}

const answerBox = () => screen.getByRole("textbox", { name: /ta réponse|your answer/i });

describe("Reunion", () => {
  afterEach(() => vi.restoreAllMocks());

  it("montre le premier mot à retrouver : son sens, sa taille, jamais sa réponse", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(
      view([word({ state: "found", hint: "chien", answer: "perro" }), word({ index: 1 })]),
    );
    await renderReunion();
    expect(await screen.findByText("maison")).toBeInTheDocument();
    expect(screen.getByText(/mot 2 sur 2|word 2 of 2/i)).toBeInTheDocument();
    expect(screen.getByText(/4 lettres|4 letters/i)).toBeInTheDocument();
    expect(screen.getByText(/3 essais restants|3 tries left/i)).toBeInTheDocument();
    expect(answerBox()).toHaveAttribute("maxLength", String(LANG_REUNION_ANSWER_MAX_CHARS));
    expect(answerBox()).toHaveAttribute("spellcheck", "false");
    expect(screen.queryByText("perro")).toBeNull();
  });

  it("un essai manqué dévoile une lettre ; Entrée valide", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word()]));
    const answer = vi.spyOn(api, "reunionAnswer").mockResolvedValue({
      outcome: "miss",
      reunion: view([word({ shown: "c", attempts_left: 2, tries: ["mesa"] })]),
    });
    await renderReunion();
    fireEvent.change(answerBox(), { target: { value: "mesa" } });
    await act(async () => fireEvent.keyDown(answerBox(), { key: "Enter" }));
    expect(answer).toHaveBeenCalledWith(7, 0, "mesa");
    expect(screen.getByRole("status")).toHaveTextContent(/pas ce mot|not this word/i);
    expect(screen.getByText(/(Début|Starts with) ?: ⁨c⁩…/)).toBeInTheDocument();
    expect(screen.getByText(/2 essais restants|2 tries left/i)).toBeInTheDocument();
    expect(screen.getByText("mesa").closest("s")).not.toBeNull();
    expect(answerBox()).toHaveValue("");
  });

  it("presque : l'essai reste dans le champ, rien n'est compté", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word({ hint: "chanson", size: 7 })]));
    vi.spyOn(api, "reunionAnswer").mockResolvedValue({ outcome: "near", reunion: view([word({ hint: "chanson", size: 7 })]) });
    await renderReunion();
    fireEvent.change(answerBox(), { target: { value: "cancion" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /valider|check/i })));
    expect(screen.getByRole("status")).toHaveTextContent(/accents/i);
    expect(answerBox()).toHaveValue("cancion");
    expect(screen.getByText(/3 essais restants|3 tries left/i)).toBeInTheDocument();
  });

  it("retrouvé : la réponse s'affiche, puis le mot suivant", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word(), word({ index: 1, hint: "chien", size: 5 })]));
    vi.spyOn(api, "reunionAnswer").mockResolvedValue({
      outcome: "found",
      reunion: view([word({ state: "found", answer: "casa", shown: undefined }), word({ index: 1, hint: "chien", size: 5 })]),
    });
    await renderReunion();
    fireEvent.change(answerBox(), { target: { value: "casa" } });
    await act(async () => fireEvent.keyDown(answerBox(), { key: "Enter" }));
    expect(screen.getByText(/retrouvé !|found it!/i)).toBeInTheDocument();
    expect(screen.getByText("casa")).toBeInTheDocument();
    const next = screen.getByRole("button", { name: /mot suivant|next word/i });
    expect(next).toHaveFocus();
    await act(async () => fireEvent.click(next));
    expect(screen.getByText("chien")).toBeInTheDocument();
    expect(answerBox()).toHaveFocus();
  });

  it("un autre mot de même sens est juste : l'écran le dit, avec le mot attendu", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word({ hint: "être", size: 5 })]));
    vi.spyOn(api, "reunionAnswer").mockResolvedValue({
      outcome: "found",
      reunion: view([word({ hint: "être", state: "found", answer: "estar", found_as: "ser" })]),
    });
    await renderReunion();
    fireEvent.change(answerBox(), { target: { value: "ser" } });
    await act(async () => fireEvent.keyDown(answerBox(), { key: "Enter" }));
    expect(screen.getByText(/« ⁨ser⁩ », qui a le même sens|“⁨ser⁩”, which means the same/)).toBeInTheDocument();
    expect(screen.getByText("estar")).toBeInTheDocument();
  });

  it("« Je ne sais pas » dévoile le mot", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word(), word({ index: 1 })]));
    const pass = vi.spyOn(api, "reunionPass").mockResolvedValue({
      outcome: "lost",
      reunion: view([word({ state: "lost", answer: "casa" }), word({ index: 1 })]),
    });
    await renderReunion();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /je ne sais pas|i don't know/i })));
    expect(pass).toHaveBeenCalledWith(7, 0);
    expect(screen.getByText(/le mot était|the word was/i)).toBeInTheDocument();
    expect(screen.getByText("casa")).toBeInTheDocument();
  });

  it("une erreur : sa phrase avec un blanc, ce qu'il avait écrit, l'explication après", async () => {
    const error = word({ kind: "error", hint: undefined, sentence: "Yo ____ contento.", wrote: "es", size: 4 });
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([error]));
    vi.spyOn(api, "reunionAnswer").mockResolvedValue({
      outcome: "found",
      reunion: view([{ ...error, state: "found", answer: "está", explanation: "Un état : estar." }]),
    });
    await renderReunion();
    expect(screen.getByRole("img", { name: /mot manquant|missing word/i })).toBeInTheDocument();
    expect(screen.queryByText(/____/)).toBeNull();
    expect(screen.getByText(/écrit « ⁨es⁩ »|written “⁨es⁩”/)).toBeInTheDocument();
    expect(screen.queryByText(/un état/i)).toBeNull();
    fireEvent.change(answerBox(), { target: { value: "está" } });
    await act(async () => fireEvent.keyDown(answerBox(), { key: "Enter" }));
    expect(screen.getByText(/un état : estar/i)).toBeInTheDocument();
  });

  it("le bilan du jour : chaque mot, retrouvé ou à revoir", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(
      view([
        word({ state: "found", answer: "casa" }),
        word({ index: 1, kind: "error", hint: undefined, sentence: "Yo ____ contento.", wrote: "es", state: "lost", answer: "está" }),
      ]),
    );
    await renderReunion();
    expect(screen.getByText(/retrouvés : 1 sur 2|found: 1 of 2/i)).toBeInTheDocument();
    expect(screen.getByText(/^retrouvé$|^found$/i)).toBeInTheDocument();
    expect(screen.getByText(/à revoir|to review/i)).toBeInTheDocument();
    // La phrase de l'erreur, la bonne forme à la place du blanc.
    expect(screen.getAllByText("está").some((el) => el.tagName === "STRONG")).toBe(true);
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("dit qu'il manque des mots plutôt que de rester vide", async () => {
    vi.spyOn(api, "reunionStart").mockRejectedValue(new ApiError("few_words", 409));
    await renderReunion();
    expect(await screen.findByRole("alert")).toHaveTextContent(/joue un épisode|play an episode/i);
  });

  it("se ferme, et l'accueil relira le défi du jour", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(view([word()]));
    const onClose = vi.fn();
    await renderReunion(onClose);
    fireEvent.click(screen.getByRole("button", { name: /fermer|close/i }));
    expect(onClose).toHaveBeenCalled();
  });

  it("en arabe, le champ s'écrit de droite à gauche", async () => {
    vi.spyOn(api, "reunionStart").mockResolvedValue(
      view([word({ hint: "livre" })], { language: "arabe", family: "arabe", rtl: true }),
    );
    await renderReunion();
    expect(answerBox()).toHaveAttribute("dir", "rtl");
  });
});
