// security.ts — Nonce de lancement (S1, B4). La coque desktop ouvre l'appli sur
// /?lt=<nonce> ; on le retient, puis on nettoie l'URL. En dev (Vite, pas de
// coque) il n'y a pas de nonce : tout reste inerte.
//
// Jamais dans un cookie (B4) : les cookies ne sont pas isolés par port, et
// toute page servie par un autre programme de 127.0.0.1 lisait `nwol_lt` — ou
// le recevait dans ses propres requêtes. Le nonce est rangé dans le stockage de
// l'origine `http://127.0.0.1:8756`, isolé par port et partagé par les onglets
// de l'appli, puis joint à chaque requête : en-tête pour `fetch`, paramètre
// pour ce qui ne peut pas porter d'en-tête (WebSocket, <img>, téléchargements).
//
// Un ?lt= n'est retenu que s'il a la forme d'un nonce ET que le serveur ne le
// refuse pas : une page web qui ouvre /?lt=n'importe-quoi ne remplace plus le
// bon, et les onglets ouverts continuent de marcher.

const STORAGE_KEY = "nwol_lt";
const LEGACY_COOKIE = "nwol_lt";
export const TOKEN_HEADER = "x-launch-token";
// Forme d'un nonce (`security.new_launch_token`, et `_TOKEN_RE` de la coque).
const TOKEN_RE = /^[A-Za-z0-9_-]{16,128}$/;

let token: string | null = null;

function readStored(): string | null {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return value && TOKEN_RE.test(value) ? value : null;
  } catch {
    return null; // stockage refusé (réglage du navigateur) : pas de nonce retenu
  }
}

function store(value: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, value);
  } catch {
    // Stockage refusé : le nonce vit en mémoire pour cet onglet.
  }
}

/** Le serveur refuse-t-il ce nonce ? `/api/health/database` l'exige sans
 *  toucher la base : il répond même quand la base est refusée (B1).
 *
 *  Seul un refus explicite (403) écarte le nonce de l'adresse. Une panne
 *  passagère au premier chargement le laisserait sinon sans nonce du tout
 *  (fenêtre native : stockage privé, vide au lancement), et une page web ne
 *  peut pas faire tomber le serveur qui vient de lui servir la page. */
async function serverRefuses(candidate: string): Promise<boolean> {
  try {
    const res = await fetch("/api/health/database", {
      headers: { [TOKEN_HEADER]: candidate },
      cache: "no-store",
    });
    return res.status === 403;
  } catch {
    return false;
  }
}

export async function initLaunchToken(): Promise<void> {
  // Le cookie des versions ≤ 0.2.8 ne doit plus traîner à la portée des autres ports.
  document.cookie = `${LEGACY_COOKIE}=; Max-Age=0; path=/; SameSite=Strict`;

  const params = new URLSearchParams(window.location.search);
  const fromUrl = params.get("lt");
  if (fromUrl !== null) {
    params.delete("lt");
    const qs = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (qs ? `?${qs}` : ""));
  }

  token = readStored();
  if (fromUrl && fromUrl !== token && TOKEN_RE.test(fromUrl) && !(await serverRefuses(fromUrl))) {
    token = fromUrl;
    store(fromUrl);
  }
}

/** En-têtes à joindre à un `fetch` de l'API. */
export function tokenHeaders(): Record<string, string> {
  return token ? { [TOKEN_HEADER]: token } : {};
}

/** `url` munie du nonce, pour ce qui ne peut pas porter d'en-tête : un lien
 *  `download` (export de la base, des journaux, du carnet). */
export function withLaunchToken(url: string): string {
  if (!token) return url;
  return `${url}${url.includes("?") ? "&" : "?"}lt=${encodeURIComponent(token)}`;
}

// Suffixe query pour les URLs WebSocket (un handshake WS ne porte pas d'en-tête choisi).
export function wsTokenSuffix(): string {
  return token ? `?lt=${encodeURIComponent(token)}` : "";
}

// Paramètre additionnel pour les URLs qui ont déjà une query (ex. <img> des
// pages PDF : impossible d'y joindre un header).
export function extraTokenParam(): string {
  return token ? `&lt=${encodeURIComponent(token)}` : "";
}
