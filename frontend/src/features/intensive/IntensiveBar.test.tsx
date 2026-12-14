// IntensiveBar.test.tsx — La barre du mode Intensif (lot G).
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { useLangStore } from "@/i18n";

import { IntensiveBar } from "./IntensiveBar";

const STATE = {
  current: { page: 3, rank: 2, units: 4 },
  unlocked_until: 3,
  start_page: 1,
  pages_validated: 2,
  page_count: 10,
  review: [],
};

describe("IntensiveBar", () => {
  it("dit où l'on en est et demande la question du passage lu", async () => {
    useLangStore.setState({ lang: "fr" });
    const onAsk = vi.fn();
    const onSkip = vi.fn();
    const onStartAt = vi.fn();
    const { rerender } = render(
      <IntensiveBar state={STATE} chapters={[{ title: "Chapitre 2", page_start: 7 }]} canSkip={false} busy={false}
        onAsk={onAsk} onSkip={onSkip} onStartAt={onStartAt} />,
    );
    expect(screen.getByText("Pages validées : 2 / 10")).toBeInTheDocument();
    expect(screen.getByText("Page 3 · passage 2 sur 4")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Je bloque" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "J'ai lu ce passage" }));
    expect(onAsk).toHaveBeenCalled();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Commencer à un chapitre" }), "7");
    expect(onStartAt).toHaveBeenCalledWith(7);
    rerender(
      <IntensiveBar state={STATE} chapters={[]} canSkip busy={false} onAsk={onAsk} onSkip={onSkip} onStartAt={onStartAt} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Je bloque" }));
    expect(onSkip).toHaveBeenCalled();
  });

  it("dit quand tout est validé", () => {
    useLangStore.setState({ lang: "fr" });
    render(
      <IntensiveBar state={{ ...STATE, current: null, pages_validated: 10 }} chapters={[]} canSkip={false} busy={false}
        onAsk={vi.fn()} onSkip={vi.fn()} onStartAt={vi.fn()} />,
    );
    expect(screen.getByText("Tout est validé.")).toBeInTheDocument();
  });

  it("ne dit pas « tout est validé » quand la recherche continue ou qu'il n'y a pas de texte", () => {
    useLangStore.setState({ lang: "fr" });
    const props = { chapters: [], canSkip: false, busy: false, onAsk: vi.fn(), onSkip: vi.fn(), onStartAt: vi.fn() };
    const { rerender } = render(<IntensiveBar state={{ ...STATE, current: null, searching: true }} {...props} />);
    expect(screen.getByText("Recherche du passage suivant…")).toBeInTheDocument();
    expect(screen.queryByText("Tout est validé.")).not.toBeInTheDocument();
    rerender(<IntensiveBar state={{ ...STATE, current: null, start_page: 4, empty: true }} {...props} />);
    expect(screen.getByText(/Rien à valider à partir de la page 4/)).toBeInTheDocument();
    expect(screen.queryByText("Tout est validé.")).not.toBeInTheDocument();
  });
});
