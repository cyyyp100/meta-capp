// features/reader/annotations/SelectionCardsDialog.tsx — Des flashcards depuis une sélection (B8).
//
// Deux chemins, dans tous les modes de lecture :
//   - « Carte rapide », sans IA : le passage au verso, la question à écrire ;
//   - « Clikoda propose » : une à trois cartes, à relire et modifier.
// Rien n'est enregistré avant « Garder » : l'élève relit toujours ce qu'il
// garde. La page et le passage partent avec la carte. Les bornes sont celles du
// serveur (`config/limits.ts`), qui les applique de toute façon.
import { Sparkles, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { api } from "../../../api/client";
import { MathText } from "../../../components/MathText";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  SELECTION_CARD_FIELD_MAX_CHARS,
  SELECTION_CARD_MAX_CARDS,
  SELECTION_CARD_QUOTE_MAX_CHARS,
} from "../../../config/limits";
import { useT } from "../../../i18n";

interface Draft {
  front: string;
  back: string;
}

export interface SelectionForCards {
  docId: number;
  page: number;
  text: string;
}

/** Le passage tel qu'il part : espaces resserrés, coupé à la borne du serveur. */
export function selectionQuote(text: string): string {
  return text.split(/\s+/).join(" ").trim().slice(0, SELECTION_CARD_QUOTE_MAX_CHARS);
}

export function SelectionCardsDialog({
  selection,
  onClose,
}: {
  selection: SelectionForCards | null;
  onClose: () => void;
}) {
  const t = useT();
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [proposing, setProposing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState("");
  // Les cartes viennent de « Clikoda propose » : leur source le dira (mention IA du partage).
  const [proposed, setProposed] = useState(false);
  const quote = selection ? selectionQuote(selection.text) : "";

  function reset() {
    setDrafts([]);
    setProposed(false);
    setProposing(false);
    setSaving(false);
    setNote("");
  }

  function close() {
    reset();
    onClose();
  }

  function quickCard() {
    setNote("");
    setProposed(false);
    setDrafts([{ front: "", back: quote.slice(0, SELECTION_CARD_FIELD_MAX_CHARS) }]);
  }

  async function propose() {
    if (!selection) return;
    setProposing(true);
    setNote("");
    try {
      const { cards } = await api.proposeSelectionCards(selection.docId, quote);
      if (cards.length) {
        setDrafts(cards.slice(0, SELECTION_CARD_MAX_CARDS));
        setProposed(true);
      }
      else setNote(t("selection_cards.no_proposal"));
    } catch {
      setNote(t("selection_cards.no_proposal"));
    } finally {
      setProposing(false);
    }
  }

  function edit(index: number, patch: Partial<Draft>) {
    setDrafts((list) => list.map((d, i) => (i === index ? { ...d, ...patch } : d)));
  }

  const ready = drafts.length > 0 && drafts.every((d) => d.front.trim() && d.back.trim());

  async function save() {
    if (!selection || !ready) return;
    setSaving(true);
    try {
      const { cards } = await api.createSelectionCards(
        selection.docId,
        selection.page,
        quote,
        drafts.map((d) => ({ front: d.front.trim(), back: d.back.trim() })),
        proposed,
      );
      const created = cards.filter((c) => c.created).length;
      toast.success(created ? t("selection_cards.saved", { n: created }) : t("selection_cards.already_known"));
      close();
    } catch {
      toast.error(t("selection_cards.save_error"));
      setSaving(false);
    }
  }

  return (
    <Dialog open={selection !== null} onOpenChange={(open) => (open ? undefined : close())}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-[620px]" data-testid="selection-cards">
        <DialogHeader>
          <DialogTitle className="font-serif text-h2">{t("selection_cards.title")}</DialogTitle>
          <DialogDescription>{t("selection_cards.from_page", { page: selection?.page ?? 1 })}</DialogDescription>
        </DialogHeader>

        <blockquote className="border-l-2 border-border pl-3 text-sm text-text-soft">
          <MathText text={quote.length > 400 ? `${quote.slice(0, 400)}…` : quote} />
        </blockquote>

        {drafts.length === 0 ? (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={quickCard}>
              {t("selection_cards.quick")}
            </Button>
            <Button onClick={() => void propose()} disabled={proposing}>
              <Sparkles className="size-4" aria-hidden />
              {proposing ? t("selection_cards.proposing") : t("selection_cards.propose")}
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            {drafts.map((draft, index) => (
              <div key={index} className="flex flex-col gap-1.5 rounded-md border border-border p-3">
                <label className="text-xs font-bold text-muted-foreground" htmlFor={`sel-front-${index}`}>
                  {t("flash.front")}
                </label>
                <textarea
                  id={`sel-front-${index}`}
                  value={draft.front}
                  maxLength={SELECTION_CARD_FIELD_MAX_CHARS}
                  rows={2}
                  autoFocus={index === 0 && !draft.front}
                  onChange={(e) => edit(index, { front: e.target.value })}
                  placeholder={t("selection_cards.front_placeholder")}
                  className="rounded-sm border border-border bg-surface p-2 text-sm"
                />
                <label className="text-xs font-bold text-muted-foreground" htmlFor={`sel-back-${index}`}>
                  {t("flash.back")}
                </label>
                <textarea
                  id={`sel-back-${index}`}
                  value={draft.back}
                  maxLength={SELECTION_CARD_FIELD_MAX_CHARS}
                  rows={3}
                  onChange={(e) => edit(index, { back: e.target.value })}
                  className="rounded-sm border border-border bg-surface p-2 text-sm"
                />
                {drafts.length > 1 ? (
                  <button
                    type="button"
                    onClick={() => setDrafts((list) => list.filter((_, i) => i !== index))}
                    className="inline-flex items-center gap-1 self-end text-xs text-muted-foreground underline"
                  >
                    <Trash2 className="size-3.5" aria-hidden />
                    {t("selection_cards.drop")}
                  </button>
                ) : null}
              </div>
            ))}
          </div>
        )}

        {note ? <p className="text-sm text-muted-foreground">{note}</p> : null}

        <div className="mt-2 flex justify-end gap-2">
          <Button variant="secondary" onClick={close}>
            {t("common.cancel")}
          </Button>
          {drafts.length > 0 ? (
            <Button onClick={() => void save()} disabled={!ready || saving}>
              {t("selection_cards.save", { n: drafts.length })}
            </Button>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
