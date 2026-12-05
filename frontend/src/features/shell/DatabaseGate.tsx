// DatabaseGate.tsx — L'application ne se monte que sur une base qui sert.
//
// Garde de version (B1) : une base écrite par une version plus récente de
// Meta-Capp n'est jamais modifiée par celle-ci. Le serveur la refuse, et toute
// son API répond 503 (nwol/server/database_guard.py). Ici, l'interface le dit,
// au lieu d'afficher des écrans vides et des erreurs en cascade.
//
// L'état est lu UNE fois, avant de monter l'application : ni les routes, ni les
// hôtes montés au-dessus d'elles (visite guidée, mode navigateur, épisodes) ne
// partent interroger une API fermée.
//
// Ce n'est pas une protection : elle vit côté serveur. Si l'état ne se lit pas
// (panne, serveur qui ne connaît pas la route), l'application se monte comme
// avant, et le serveur reste seul juge.
import { useQuery } from "@tanstack/react-query";
import { Download, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";

import { api } from "@/api/client";
import type { DatabaseState } from "@/api/types";
import { Button } from "@/components/ui/button";

import { useT } from "../../i18n";

type Refusal = Exclude<DatabaseState, { state: "ok" }>;

export function DatabaseGate({ children }: { children: ReactNode }) {
  const { data, isPending } = useQuery({
    queryKey: ["database-state"],
    queryFn: api.databaseState,
    // Une réponse locale, en quelques millisecondes : la retenter, c'est
    // retarder d'autant l'ouverture de l'application.
    retry: false,
    staleTime: Infinity,
  });
  if (isPending) return null;
  if (data && data.state !== "ok") return <RefusedDatabaseScreen refusal={data} />;
  return <>{children}</>;
}

function RefusedDatabaseScreen({ refusal }: { refusal: Refusal }) {
  const t = useT();
  const tooNew = refusal.state === "too_new" ? refusal : null;
  return (
    <main
      aria-labelledby="database-refused-title"
      className="grid min-h-screen place-items-center bg-background p-8"
    >
      <div className="flex max-w-lg flex-col items-center gap-4 text-center">
        <ShieldAlert className="size-8 text-muted-foreground" aria-hidden />
        <h1 id="database-refused-title" className="font-serif text-h2 font-bold tracking-tight">
          {t(tooNew ? "dbgate.title" : "dbgate.unavailable_title")}
        </h1>
        <p className="text-sm text-text-soft">{t(tooNew ? "dbgate.too_new_body" : "dbgate.unavailable_body")}</p>
        {tooNew && (
          <>
            {/* `download_url` vaut TOUJOURS la constante serveur `RELEASES_PAGE`
                (server/routers/health.py), comme sur Réglages ▸ Mises à jour. */}
            <Button asChild>
              <a href={tooNew.download_url} target="_blank" rel="noreferrer noopener">
                <Download className="size-4" aria-hidden />
                {t("dbgate.download")}
              </a>
            </Button>
            <p className="text-xs text-muted-foreground">
              {t("dbgate.details", { found: tooNew.found, supported: tooNew.supported })}
            </p>
          </>
        )}
      </div>
    </main>
  );
}
