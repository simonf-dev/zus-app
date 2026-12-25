"""Zarovnání křivky výšky s notami.

Jde o DTW, kde jedna osa jsou noty z partitury a druhá rámce nahrávky po 10 ms.
Každý rámec patří právě jednomu stavu a stavy jdou jen dopředu:

    E_0  N_0  E_1  N_1  E_2 ... N_{n-1}  E_n

N_i  = „hraje se nota i“ – cena rámce podle odchylky výšky v půltónech.
       Nota je řetízek K_i podstavů (jeden rámec = jeden krok). Odejít z noty jde až
       po L_i rámcích (~35 % očekávané délky) a odchod před K_i rámci (~70 %) stojí
       penalizaci úměrnou zkrácení. Bez modelu délky by DP opakované noty stejné výšky
       nebo noty o čtvrttón vedle „smrsklo“ na pár rámců.
E_i  = „něco navíc mezi notou i-1 a i“ – pevná cena za znělý rámec. Sem padnou
       navíc zahrané tóny. E_0 a E_n jsou začátek/konec (ladění, šum, ticho).
Skok  N_{i-1} -> N_{i+1} (s penalizací) = nota i vynechaná.

Přechod na další notu je levnější v rámcích, kde detektor nástupů vidí nasazení
smyčcem. Díky tomu jde rozdělit opakované noty stejné výšky (tam výška nepomůže).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit

U_COST = 0.15  # cena nejistého/neznělého rámce (stejná pro všechny stavy => neutrální)
G_COST = 0.55  # cena znělého rámce v „navíc“ stavu mezi notami
EDGE_COST = 0.30  # cena znělého rámce před první / po poslední notě
ENTER_EXTRA = 2.0  # cena za vstup do „navíc“ stavu
ADV_COST = 1.0  # cena přechodu na další notu bez nástupu (s nástupem až ~0,1)
SKIP_COST = 6.0  # cena za vynechání jedné noty
EDGE_SKIP_COST = 1.5  # cena za notu nezahranou na konci/začátku (useknutá nahrávka)
OCTAVE_PENALTY = 0.4  # oktávová chyba detektoru je pravděpodobnější než oktávová chyba žáka
DEAD_ZONE = 0.75  # půltónu: do této odchylky výška hranici noty neovlivní
MIN_DUR_FRAC = 0.20  # nota trvá aspoň tolik své očekávané délky (tvrdá mez)
SOFT_DUR_FRAC = 0.60  # pod tolik své délky se platí penalizace
SHORT_PENALTY = 2.0  # penalizace za notu zkrácenou až na minimum
MAX_MIN_FRAMES = 20
LOOKAHEAD = 8  # rámců
MAX_SOFT_FRAMES = 45


@dataclass
class Alignment:
    note_frames: list[tuple[int, int]]  # [start, end) rámce pro každou notu; vynechaná => (x, x)
    skipped: list[bool]
    extra_segments: list[tuple[int, int, int]]  # (after_note_idx, start, end)


def note_cost_matrix(midi: np.ndarray, voiced: np.ndarray, targets: np.ndarray, dead_zone: float = DEAD_ZONE) -> np.ndarray:
    """cost[i, t] pro notu i a rámec t, 0..1."""
    m = np.where(voiced, midi, 0.0)[None, :]
    d = np.abs(m - targets[:, None])
    d = np.minimum(d, np.minimum(np.abs(d - 12.0), np.abs(d - 24.0)) + OCTAVE_PENALTY)
    # mrtvá zóna: čtvrttónová chyba nesmí posunout hranici noty k sousednímu půltónu –
    # o hranici pak rozhodují nástupy a délky, výška až u větších rozdílů
    c = np.clip((d - dead_zone) / (2.0 - dead_zone), 0.0, 1.0)
    return np.where(voiced[None, :], c, U_COST)


@njit(cache=True)
def _dp(cost, voiced, adv, L, K):  # pragma: no cover - numba
    n, T = cost.shape
    cb = np.zeros(n + 1, dtype=np.int64)  # začátek řetízku noty i v poli C
    for i in range(n):
        cb[i + 1] = cb[i] + K[i]
    NC = cb[n]
    INF = 1e18
    C = np.full(NC, INF)  # podstavy not
    E = np.full(n + 1, INF)  # E_0..E_n
    C2 = np.empty(NC)
    E2 = np.empty(n + 1)
    X = np.empty(n)  # nejlepší „odchod“ z noty i (v čase t-1)
    XJ = np.empty(n, dtype=np.int64)

    # zpětné ukazatele jen tam, kde je volba
    b_entry = np.zeros((T, n), dtype=np.uint8)  # 2 z E_i, 3 z noty i-1, 4 přeskok 1, 5 přeskok 2, 6 z E_0, 0 zůstal (K=1)
    b_last = np.zeros((T, n), dtype=np.uint8)  # poslední podstav: 0 zůstal, 1 z předchozího
    b_e = np.zeros((T, n + 1), dtype=np.uint8)  # 0 zůstal, 1 z noty k-1
    b_xj = np.zeros((T, n), dtype=np.int16)  # který podstav noty i byl odchodem v t-1
    b_tail = np.zeros(T, dtype=np.int32)  # z které noty se vešlo do E_n (useknutý konec)

    E[0] = EDGE_COST if voiced[0] else U_COST

    for t in range(1, T):
        vt = voiced[t]
        a = adv[t]
        # odchody z not
        for i in range(n):
            best = INF
            bj = K[i] - 1
            k = K[i]
            for j in range(L[i] - 1, k):
                pen = SHORT_PENALTY * (k - 1 - j) / k if j < k - 1 else 0.0
                c = C[cb[i] + j] + pen
                if c < best:
                    best = c
                    bj = j
            X[i] = best
            XJ[i] = bj
            b_xj[t, i] = bj
        # E stavy
        for e in range(n + 1):
            best = E[e]
            code = 0
            if e > 0:
                c = X[e - 1] + (0.0 if e == n else ENTER_EXTRA)
                if c < best:
                    best = c
                    code = 1
            if e == n:
                b_tail[t] = n - 1
                for i in range(n - 1):
                    c = X[i] + EDGE_SKIP_COST * (n - 1 - i)
                    if c < best:
                        best = c
                        code = 1
                        b_tail[t] = i
            if e == 0 or e == n:
                local = EDGE_COST if vt else U_COST
            else:
                local = G_COST if vt else U_COST
            E2[e] = best + local
            b_e[t, e] = code
        # noty
        for i in range(n):
            lc = cost[i, t]
            # vstup
            best = E[i] + a
            code = 2
            if i >= 1:
                c = X[i - 1] + a
                if c < best:
                    best = c
                    code = 3
            if i >= 2:
                c = X[i - 2] + a + SKIP_COST
                if c < best:
                    best = c
                    code = 4
            if i >= 3:
                c = X[i - 3] + a + 2 * SKIP_COST
                if c < best:
                    best = c
                    code = 5
            if i >= 1:  # nahrávka začíná až uprostřed
                c = E[0] + a + EDGE_SKIP_COST * i
                if c < best:
                    best = c
                    code = 6
            k = K[i]
            if k == 1:
                if C[cb[i]] < best:
                    best = C[cb[i]]
                    code = 0
                C2[cb[i]] = best + lc
                b_entry[t, i] = code
                continue
            C2[cb[i]] = best + lc
            b_entry[t, i] = code
            for j in range(1, k - 1):
                C2[cb[i] + j] = C[cb[i] + j - 1] + lc
            # poslední podstav: zůstat, nebo z předchozího
            s_last = cb[i] + k - 1
            if C[s_last] <= C[s_last - 1]:
                C2[s_last] = C[s_last] + lc
                b_last[t, i] = 0
            else:
                C2[s_last] = C[s_last - 1] + lc
                b_last[t, i] = 1
        for s in range(NC):
            C[s] = C2[s]
        for e in range(n + 1):
            E[e] = E2[e]

    # konec: E_n nebo odchod z poslední noty
    best_last = INF
    bj = K[n - 1] - 1
    for j in range(L[n - 1] - 1, K[n - 1]):
        if C[cb[n - 1] + j] < best_last:
            best_last = C[cb[n - 1] + j]
            bj = j
    # path: pro každý rámec (typ, index, podstav): typ 0 = E, 1 = nota
    p_type = np.zeros(T, dtype=np.int64)
    p_idx = np.zeros(T, dtype=np.int64)
    if E[n] <= best_last:
        typ, idx, j = 0, n, 0
    else:
        typ, idx, j = 1, n - 1, bj
    for t in range(T - 1, -1, -1):
        p_type[t] = typ
        p_idx[t] = idx
        if t == 0:
            break
        if typ == 0:
            if b_e[t, idx] == 1:
                src = b_tail[t] if idx == n else idx - 1
                typ, idx, j = 1, src, b_xj[t, src]
        else:
            i = idx
            k = K[i]
            if j == 0:
                code = b_entry[t, i]
                if code == 0:
                    pass
                elif code == 2:
                    typ, idx, j = 0, i, 0
                elif code == 6:
                    typ, idx, j = 0, 0, 0
                else:
                    pi = i - (code - 2)
                    typ, idx, j = 1, pi, b_xj[t, pi]
            elif j == k - 1:
                if b_last[t, i] == 1:
                    j = j - 1
            else:
                j = j - 1
    return p_type, p_idx


def onset_bonus(onset_env: np.ndarray) -> np.ndarray:
    """Cena přechodu na další notu v každém rámci: ADV_COST bez nástupu, ~0.1 na silném nástupu."""
    o = np.clip(onset_env, 0.0, 1.0)
    # špička toku přichází až uprostřed nasazení (~30–80 ms po začátku tónu):
    # bonus platí i v okně LOOKAHEAD rámců před ní
    o = np.max(np.stack([np.pad(o[k:], (0, k)) for k in range(LOOKAHEAD + 1)]), axis=0)
    return ADV_COST * (1.0 - 0.9 * o)


def duration_frames(durations_s: np.ndarray, hop_s: float, tempo_scale: float = 1.0):
    """(L, K): tvrdé minimum a měkká mez délky v rámcích; tempo_scale > 1 = hraje pomaleji."""
    exp = durations_s * min(tempo_scale, 1.0) / hop_s
    L = np.clip(np.floor(MIN_DUR_FRAC * exp), 1, MAX_MIN_FRAMES).astype(np.int64)
    K = np.clip(np.floor(SOFT_DUR_FRAC * exp), 1, MAX_SOFT_FRAMES).astype(np.int64)
    K = np.maximum(K, L)
    return L, K


def _tone_span(voiced: np.ndarray, run: int = 8) -> tuple[int, int]:
    """Rámce od prvního do posledního souvislého tónu (aspoň `run` znělých rámců)."""
    if len(voiced) < run:
        return 0, len(voiced)
    n = np.convolve(voiced.astype(int), np.ones(run, dtype=int), mode="valid")
    idx = np.flatnonzero(n == run)
    if not len(idx):
        return 0, len(voiced)
    return max(0, int(idx[0]) - 3), min(len(voiced), int(idx[-1]) + run + 3)


def align(midi: np.ndarray, conf: np.ndarray, targets: np.ndarray, onset_env: np.ndarray, durations_s: np.ndarray, hop_s: float, tempo_scale: float = 1.0, conf_thr: float = 0.5, dead_zone: float = DEAD_ZONE) -> Alignment:
    voiced = (conf >= conf_thr) & ~np.isnan(midi)
    cost = note_cost_matrix(np.nan_to_num(midi), voiced, targets.astype(np.float64), dead_zone)
    # manipulace s telefonem, kroky nebo rána před prvním tónem nejsou nota
    a, b = _tone_span(voiced)
    cost[:, :a] = 1.0
    cost[:, b:] = 1.0
    adv = onset_bonus(onset_env).astype(np.float64)
    L, K = duration_frames(durations_s, hop_s, tempo_scale)
    # nahrávka kratší než součet minim -> zmírnit
    if L.sum() > 0.8 * len(midi):
        f = 0.8 * len(midi) / L.sum()
        L = np.maximum(1, (L * f).astype(np.int64))
        K = np.maximum(L, (K * f).astype(np.int64))
    p_type, p_idx = _dp(cost, voiced, adv, L, K)

    n = len(targets)
    T = len(p_type)
    note_frames: list[tuple[int, int] | None] = [None] * n
    extras: list[tuple[int, int, int]] = []
    t = 0
    while t < T:
        typ, idx = p_type[t], p_idx[t]
        u = t
        while u < T and p_type[u] == typ and p_idx[u] == idx:
            u += 1
        if typ == 1:
            note_frames[idx] = (t, u)
        elif 0 < idx < n:
            extras.append((int(idx) - 1, t, u))
        t = u
    skipped = [nf is None for nf in note_frames]
    last = 0
    out = []
    for i in range(n):
        nf = note_frames[i]
        if nf is None:
            out.append((last, last))
        else:
            out.append(nf)
            last = nf[1]
    return Alignment(note_frames=out, skipped=skipped, extra_segments=extras)
