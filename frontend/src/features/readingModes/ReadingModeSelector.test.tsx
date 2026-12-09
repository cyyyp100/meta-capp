// ReadingModeSelector.test.tsx — Lecture ou Étude, un réglage pour toute l'appli (lot D).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, type ReadingModesPayload } from "@/api/client";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useLangStore } from "@/i18n";

import { ReadingModeSelector } from "./ReadingModeSelector";

const flags = { entry_sas: true, exit_sas: true, questions: true, spontaneous: true, auto_flashcards: true, submodes: [] };
const catalogue = (current: string): ReadingModesPayload => ({
  modes: { lecture: { ...flags, questions: false }, etude: flags, intensif: { ...flags, spontaneous: false, intensive: true } },
  visible: ["lecture", "etude", "intensif"],
  current,
  submode: "normal",
});

function renderSelector(onChanged = vi.fn()) {
  useLangStore.setState({ lang: "fr" });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TooltipProvider>
        <ReadingModeSelector onChanged={onChanged} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return onChanged;
}

describe("ReadingModeSelector", () => {
  afterEach(() => vi.restoreAllMocks());

  it("propose les modes du serveur et change le réglage", async () => {
    vi.spyOn(api, "readingModes").mockResolvedValueOnce(catalogue("etude")).mockResolvedValue(catalogue("lecture"));
    const set = vi.spyOn(api, "setPreferences").mockResolvedValue({ preferences: {} as never });
    const onChanged = renderSelector();
    const lecture = await screen.findByRole("radio", { name: "Lecture" });
    expect(screen.getByRole("radio", { name: "Étude" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(lecture);
    expect(set).toHaveBeenCalledWith({ reading_mode: "lecture" });
    expect(onChanged).toHaveBeenCalledWith("lecture");
    expect(screen.getByRole("radio", { name: "Intensif" })).toBeInTheDocument();
  });

  it("ne propose rien tant qu'il n'y a qu'un mode", async () => {
    vi.spyOn(api, "readingModes").mockResolvedValue({ ...catalogue("etude"), visible: ["etude"] });
    renderSelector();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
  });
});
