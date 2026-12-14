// features/share/ShareDialog.tsx — Partager une carte : la copier ou l'enregistrer (D6).
//
// La carte est dessinée par le serveur LOCAL (nwol/services/share.py) : rien ne
// quitte la machine. L'aperçu est l'image exacte qui sera copiée ou enregistrée.
// « Enregistrer » écrit dans Téléchargements/Meta-Capp, sans jamais écraser un
// fichier, et propose de l'afficher dans son dossier — seulement lui.
import { Share2 } from "lucide-react";
import { useState } from "react";

import { api, type ShareKind, type SharePayload } from "@/api/client";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { useT } from "@/i18n";

interface Rendered {
  data_uri: string;
  text: string;
  title: string;
}

// Décodé sur place : `fetch(data:…)` relève de `connect-src`, que la CSP du
// serveur (S9) limite à 'self' — la copie échouerait à chaque fois.
function dataUriToBlob(dataUri: string): Blob {
  const comma = dataUri.indexOf(",");
  const meta = dataUri.slice(0, comma);
  const type = meta.slice(5).split(";")[0] || "application/octet-stream";
  const binary = atob(dataUri.slice(comma + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

export function ShareDialog({
  kind,
  payload,
  label,
  className,
}: {
  kind: ShareKind;
  payload: SharePayload;
  label?: string;
  className?: string;
}) {
  const t = useT();
  const [rendered, setRendered] = useState<Rendered | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ name: string; token: string } | null>(null);

  async function open(next: boolean) {
    if (!next) return;
    setRendered(null);
    setStatus(null);
    setSaved(null);
    try {
      setRendered(await api.shareRender(kind, payload));
    } catch {
      setStatus(t("share.error"));
    }
  }

  async function copyImage() {
    if (!rendered) return;
    try {
      const png = dataUriToBlob(rendered.data_uri);
      await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
      setStatus(t("share.image_copied"));
    } catch {
      setStatus(t("share.image_copy_unavailable"));
    }
  }

  async function copyText() {
    if (!rendered) return;
    try {
      await navigator.clipboard.writeText(rendered.text);
      setStatus(t("share.text_copied"));
    } catch {
      setStatus(t("share.text_copy_unavailable"));
    }
  }

  async function save(format: "png" | "pdf") {
    try {
      setSaved(await api.shareSave(kind, payload, format));
      setStatus(null);
    } catch {
      setStatus(t("share.error"));
    }
  }

  const btn =
    "rounded-sm border border-border bg-surface px-3 py-1.5 text-sm font-semibold hover:bg-surface-soft disabled:opacity-50";
  return (
    <Dialog onOpenChange={(next) => void open(next)}>
      <DialogTrigger asChild>
        <button
          type="button"
          className={className ?? "inline-flex items-center gap-1 text-[11px] text-brand-ink hover:underline"}
        >
          <Share2 className="size-3" aria-hidden />
          {label ?? t("share.button")}
        </button>
      </DialogTrigger>
      <DialogContent className="max-w-2xl" data-testid="share-dialog">
        <DialogHeader>
          <DialogTitle>{t("share.title")}</DialogTitle>
          <DialogDescription>{t("share.local_only")}</DialogDescription>
        </DialogHeader>
        {rendered ? (
          <img
            src={rendered.data_uri}
            alt={rendered.title}
            className="max-h-[50vh] w-full rounded-sm border border-border bg-white object-contain"
          />
        ) : (
          <p className="text-sm text-muted-foreground">{status ?? t("common.loading")}</p>
        )}
        <div className="flex flex-wrap gap-2">
          <button type="button" className={btn} disabled={!rendered} onClick={() => void copyImage()}>
            {t("share.copy_image")}
          </button>
          <button type="button" className={btn} disabled={!rendered} onClick={() => void copyText()}>
            {t("share.copy_text")}
          </button>
          {(["png", "pdf"] as const).map((format) => (
            <button key={format} type="button" className={btn} disabled={!rendered} onClick={() => void save(format)}>
              {t("share.save", { format: format.toUpperCase() })}
            </button>
          ))}
        </div>
        {saved && (
          <p className="m-0 text-sm">
            {t("share.saved", { name: saved.name })}{" "}
            <button
              type="button"
              className="font-semibold underline"
              onClick={() => void api.shareReveal(saved.token).catch(() => setStatus(t("share.error")))}
            >
              {t("share.reveal")}
            </button>
          </p>
        )}
        {rendered && status && (
          <p className="m-0 text-sm text-muted-foreground" role="status">
            {status}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
