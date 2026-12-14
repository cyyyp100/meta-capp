// Nonce de lancement (S1, B4) côté client : capture depuis l'URL après accord du
// serveur, stockage de l'origine (jamais un cookie), URL nettoyée, en-tête et
// paramètres corrects.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  extraTokenParam,
  initLaunchToken,
  tokenHeaders,
  withLaunchToken,
  wsTokenSuffix,
} from "./security";

const GOOD = "bon-nonce-de-lancement-0123456789abcdef";
const OLD = "ancien-nonce-de-lancement-0123456789ab";

/** Le serveur n'accepte que `accepted` (en-tête `x-launch-token`). */
function server(accepted: string | null) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    const sent = new Headers(init?.headers).get("x-launch-token");
    return new Response("{}", { status: sent !== null && sent === accepted ? 200 : 403 });
  });
}

describe("initLaunchToken", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    document.cookie = "nwol_lt=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    window.history.replaceState(null, "", "/");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("retient un ?lt= que le serveur accepte, sans cookie, et nettoie l'URL", async () => {
    const fetchMock = server(GOOD);
    window.history.replaceState(null, "", `/reader/3?lt=${GOOD}&autre=1`);

    await initLaunchToken();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(window.location.pathname).toBe("/reader/3");
    expect(window.location.search).toBe("?autre=1");
    expect(document.cookie).not.toContain("nwol_lt");
    expect(localStorage.getItem("nwol_lt")).toBe(GOOD);
    expect(tokenHeaders()).toEqual({ "x-launch-token": GOOD });
    expect(wsTokenSuffix()).toBe(`?lt=${GOOD}`);
    expect(extraTokenParam()).toBe(`&lt=${GOOD}`);
  });

  it("ignore un ?lt= que le serveur refuse : le nonce connu reste", async () => {
    // B4 : une page web ouvrait /?lt=n'importe-quoi et cassait les onglets ouverts.
    localStorage.setItem("nwol_lt", GOOD);
    server(GOOD);
    window.history.replaceState(null, "", `/?lt=${OLD}`);

    await initLaunchToken();

    expect(localStorage.getItem("nwol_lt")).toBe(GOOD);
    expect(tokenHeaders()).toEqual({ "x-launch-token": GOOD });
    expect(window.location.search).toBe("");
  });

  it.each([
    ["trop court", "abc"],
    ["attributs de cookie injectés", "x; Max-Age=99999999; Domain=127.0.0.1"],
    ["caractères hors nonce", "jeton<script>alert(1)</script>0123456789"],
  ])("rejette sans même demander au serveur un ?lt= mal formé (%s)", async (_cas, value) => {
    localStorage.setItem("nwol_lt", GOOD);
    const fetchMock = server(value);
    window.history.replaceState(null, "", `/?lt=${encodeURIComponent(value)}`);

    await initLaunchToken();

    expect(fetchMock).not.toHaveBeenCalled();
    expect(tokenHeaders()).toEqual({ "x-launch-token": GOOD });
    expect(document.cookie).not.toContain("nwol_lt");
  });

  it("garde le ?lt= si le serveur ne répond pas : une page web ne peut pas provoquer la panne", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    window.history.replaceState(null, "", `/?lt=${GOOD}`);

    await initLaunchToken();

    expect(tokenHeaders()).toEqual({ "x-launch-token": GOOD });
    expect(localStorage.getItem("nwol_lt")).toBe(GOOD);
  });

  it("un nouveau lancement remplace le nonce du précédent", async () => {
    localStorage.setItem("nwol_lt", OLD);
    server(GOOD);
    window.history.replaceState(null, "", `/?lt=${GOOD}`);

    await initLaunchToken();

    expect(localStorage.getItem("nwol_lt")).toBe(GOOD);
  });

  it("un onglet ouvert à la main reprend le nonce rangé par l'appli", async () => {
    localStorage.setItem("nwol_lt", GOOD);
    const fetchMock = server(GOOD);

    await initLaunchToken();

    expect(fetchMock).not.toHaveBeenCalled();
    expect(wsTokenSuffix()).toBe(`?lt=${GOOD}`);
  });

  it("efface le cookie des versions précédentes", async () => {
    document.cookie = `nwol_lt=${OLD}; path=/`;
    server(null);

    await initLaunchToken();

    expect(document.cookie).not.toContain("nwol_lt");
  });

  it("reste inerte sans nonce (dev)", async () => {
    server(null);
    await initLaunchToken();
    expect(tokenHeaders()).toEqual({});
    expect(wsTokenSuffix()).toBe("");
    expect(extraTokenParam()).toBe("");
    expect(withLaunchToken("/api/data/export")).toBe("/api/data/export");
  });
});

describe("withLaunchToken", () => {
  it("ajoute le nonce à l'adresse d'un téléchargement", async () => {
    localStorage.setItem("nwol_lt", GOOD);
    window.history.replaceState(null, "", "/");
    await initLaunchToken();
    expect(withLaunchToken("/api/data/export")).toBe(`/api/data/export?lt=${GOOD}`);
    expect(withLaunchToken("/api/x?a=1")).toBe(`/api/x?a=1&lt=${GOOD}`);
  });
});
