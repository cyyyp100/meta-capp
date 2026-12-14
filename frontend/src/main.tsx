import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { ConfirmProvider } from "@/components/ui/confirm";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";

import { App } from "./App";
import { queryClient } from "./api/queryClient";
import { initLaunchToken } from "./api/security";
import { DatabaseGate } from "./features/shell/DatabaseGate";
import { installDropGuard } from "./features/shell/dropGuard";
// Polices embarquées : voir l'en-tête de fonts.css (aucun CDN).
import "./theme/fonts.css";
import "./theme/tokens.css";

// Un dépôt hors des zones prévues n'ouvre rien (B4) : posé avant tout rendu.
installDropGuard();

// Avant tout rendu : le nonce de lancement (coque desktop), vérifié par le
// serveur avant d'être retenu (B4). Une requête locale, quelques millisecondes.
void initLaunchToken().finally(render);

function render(): void {
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        {/* `delayDuration` court : dans une app de bureau la souris ne « survole
            pas par accident » comme sur le web, une infobulle lente frustre. */}
        <TooltipProvider delayDuration={250} skipDelayDuration={500}>
          <ConfirmProvider>
            <BrowserRouter>
              {/* Une base refusée (écrite par une version plus récente) : un écran
                  « Mets à jour Meta-Capp » à la place de toute l'application. */}
              <DatabaseGate>
                <App />
              </DatabaseGate>
            </BrowserRouter>
          </ConfirmProvider>
          {/* Rendu en portail, hors du Router : les toasts survivent aux changements
              de route (une erreur d'import reste lisible après la navigation). */}
          <Toaster position="bottom-right" closeButton richColors={false} />
        </TooltipProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}
