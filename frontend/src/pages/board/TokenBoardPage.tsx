import React, { memo, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Clock, Maximize2, Minimize2, Volume2, VolumeX } from "lucide-react";
import { api } from "../../api/client";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { isNetworkOfflineError, readOfflineCache, saveOfflineCache } from "../../utils/offlineSync";
import type { Canteen, PublicBoardTokenItem, PublicPickupBoardResponse } from "../../types";
import { playOrderAlertChime } from "../../utils/notifications";
import { shortToken } from "../../utils/token";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { Button, Select } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";

const ReadyTokenTile = memo(({ t }: { t: PublicBoardTokenItem }) => (
  <div className="flex flex-col items-center justify-center rounded-2xl border-2 border-emerald-400/70 bg-emerald-900/65 px-5 py-6 text-center shadow-lg">
    <div className="text-5xl md:text-6xl xl:text-7xl font-black tracking-wider text-white font-mono">
      {shortToken(t.token_code)}
    </div>
    <div className="mt-2 rounded-full bg-emerald-400/20 px-3 py-0.5 text-xs font-extrabold uppercase tracking-wider text-emerald-200">
      READY FOR PICKUP
    </div>
  </div>
));

const PreparingTokenPill = memo(({ t }: { t: PublicBoardTokenItem }) => (
  <div className="rounded-xl border border-amber-500/30 bg-slate-800/90 px-3 py-2.5 text-center">
    <div className="text-2xl md:text-3xl font-black tracking-wider text-white font-mono">{shortToken(t.token_code)}</div>
    <div className="mt-0.5 truncate text-[11px] font-semibold text-amber-300/90">{t.counter_name}</div>
  </div>
));

const CollectedTokenPill = memo(({ t }: { t: PublicBoardTokenItem }) => (
  <div className="rounded-xl border border-slate-800 bg-slate-800/60 px-3 py-2 text-center">
    <div className="text-xl md:text-2xl font-black font-mono text-slate-300">{shortToken(t.token_code)}</div>
    <div className="truncate text-[10px] text-slate-400 mt-0.5">{t.counter_name}</div>
  </div>
));

export const TokenBoardPage: React.FC = () => {
  const { canteenId: routeCanteenId } = useParams<{ canteenId?: string }>();
  const qc = useQueryClient();
  const { user, accessToken } = useAppStore();
  const isStaff = Boolean(
    accessToken &&
      user?.roles?.some((r) =>
        ["super_admin", "college_admin", "canteen_manager", "kitchen_staff", "pickup_staff", "cashier"].includes(r)
      )
  );
  const [selectedId, setSelectedId] = useState(routeCanteenId || "");
  const [voiceEnabled, setVoiceEnabled] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [latestReadyBanner, setLatestReadyBanner] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const announcedTokens = useRef<Set<string>>(new Set());
  const seededReadyRef = useRef(false);
  const lastCachedVerRef = useRef<string | null>(null);

  useEffect(() => {
    if (routeCanteenId) {
      setSelectedId(routeCanteenId);
    }
  }, [routeCanteenId]);

  const { data: canteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    staleTime: 60_000,
    queryFn: async () => (await api.get("/canteens")).data,
  });

  // Default public cafeteria TV display to Main Canteen (Counter 1 & Counter 2 side-by-side)
  useEffect(() => {
    if (!routeCanteenId && !selectedId && canteens.length > 0) {
      const main = canteens.find((c) => c.slug === "main-canteen") || canteens[0];
      if (main) setSelectedId(main.id);
    }
  }, [routeCanteenId, selectedId, canteens]);

  const activeScope = selectedId || routeCanteenId || "all";
  const publicBoardEndpoint =
    activeScope === "all" ? "/pickup/public-board" : `/pickup/public-board?canteen_id=${activeScope}`;
  const ssePath =
    activeScope === "all" ? "/realtime/board/stream" : `/realtime/board/stream?canteen_id=${activeScope}`;
  const wsPath = activeScope === "all" ? "/ws/board/all" : `/ws/board/${activeScope}`;

  // Staff screens with a valid token optionally get push invalidation; unauthenticated cafeteria TVs
  // use CDN-cached ETag polling with zero 401 overhead.
  const { status: syncStatus, lastSyncedAt } = useRealtimeSync<any>({
    enabled: Boolean(activeScope && isStaff),
    ssePath,
    wsPath,
    queryKeys: [["public-pickup-board", activeScope]],
    onSnapshot: () => {
      qc.invalidateQueries({ queryKey: ["public-pickup-board", activeScope] });
    },
  });

  const { data: board, isLoading: boardLoading, isError: boardError, dataUpdatedAt } = useQuery<PublicPickupBoardResponse>({
    queryKey: ["public-pickup-board", activeScope],
    enabled: Boolean(activeScope),
    queryFn: async () => {
      try {
        const res = await api.get<PublicPickupBoardResponse>(publicBoardEndpoint);
        const live = res.data;
        if (live?.version && live.version !== lastCachedVerRef.current) {
          lastCachedVerRef.current = live.version;
          saveOfflineCache(`public-pickup-board:${activeScope}`, live);
        }
        return live;
      } catch (err) {
        if (isNetworkOfflineError(err)) {
          const cached = readOfflineCache<PublicPickupBoardResponse>(`public-pickup-board:${activeScope}`);
          if (cached) return cached.data;
        }
        throw err;
      }
    },
    staleTime: 1500,
    retry: false,
    refetchInterval: () =>
      typeof navigator !== "undefined" && navigator.onLine === false
        ? false
        : isStaff && syncStatus === "live"
        ? 10000
        : 3000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });

  const effectiveSyncedAt =
    dataUpdatedAt && (!lastSyncedAt || dataUpdatedAt > lastSyncedAt.getTime())
      ? new Date(dataUpdatedAt)
      : lastSyncedAt;
  const displaySyncStatus =
    typeof navigator !== "undefined" && navigator.onLine === false
      ? "offline"
      : dataUpdatedAt > 0 && Date.now() - dataUpdatedAt < 8000
      ? "live"
      : syncStatus;

  useEffect(() => {
    const onFsChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  useEffect(() => {
    seededReadyRef.current = false;
    announcedTokens.current.clear();
  }, [activeScope]);

  useEffect(() => {
    if (!board?.ready_for_pickup) return;
    if (!seededReadyRef.current) {
      for (const t of board.ready_for_pickup) {
        announcedTokens.current.add(`${t.counter_code}:${t.token_code}`);
      }
      seededReadyRef.current = true;
      return;
    }

    for (const t of board.ready_for_pickup) {
      const announceKey = `${t.counter_code}:${t.token_code}`;
      if (!announcedTokens.current.has(announceKey)) {
        announcedTokens.current.add(announceKey);
        const displayTok = shortToken(t.token_code);
        setLatestReadyBanner(`NOW READY • Token ${displayTok} at ${t.counter_name}`);
        if (voiceEnabled) {
          playOrderAlertChime(true);
          if ("speechSynthesis" in window) {
            const utter = new SpeechSynthesisUtterance(
              `Token ${displayTok.split("").join(" ")} is ready for pickup at ${t.counter_name}`
            );
            window.speechSynthesis.speak(utter);
          }
        }
      }
    }
  }, [board, voiceEnabled]);

  useEffect(() => {
    if (!latestReadyBanner) return;
    const t = setTimeout(() => setLatestReadyBanner(null), 8000);
    return () => clearTimeout(t);
  }, [latestReadyBanner]);

  const toggleFullscreen = async () => {
    try {
      if (!document.fullscreenElement) {
        await (containerRef.current || document.documentElement).requestFullscreen();
      } else {
        await document.exitFullscreen();
      }
    } catch {
      // fullscreen blocked by browser policy
    }
  };

  const counterColumns = board?.counters || [];

  return (
    <div
      ref={containerRef}
      className="min-h-screen bg-slate-950 text-white p-4 md:p-6 flex flex-col gap-5"
    >
      {/* Top TV Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div className="flex items-center gap-4">
          <Link to="/" className="rounded-xl bg-slate-800 p-2 text-slate-300 hover:text-white" title="Exit Display">
            <ArrowLeft className="h-5 w-5" />
          </Link>
          <BrandLogo size="md" variant="dark" />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold uppercase tracking-widest text-[#fdedce]">
                CAFETERIA PICKUP DISPLAY • PUBLIC TOKEN BOARD
              </span>
              <RealtimeStatusBadge status={displaySyncStatus} lastSyncedAt={effectiveSyncedAt} darkSurface />
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">
                {board?.ready_for_pickup?.length || 0} READY • {board?.now_preparing?.length || 0} PREPARING
              </span>
            </div>
            <h1 className="text-2xl md:text-4xl font-black tracking-tight">
              {board?.canteen_name || "CollegeBites Cafeteria"}
            </h1>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Select
            value={activeScope}
            onChange={(e) => setSelectedId(e.target.value)}
            className="w-60 bg-slate-900 border-slate-700 text-white"
            aria-label="Select Pickup Display Canteen"
          >
            <option value="all">All Cafeteria Counters (Live)</option>
            {canteens.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>

          <Button
            variant={voiceEnabled ? "primary" : "outline"}
            size="sm"
            onClick={() => {
              const next = !voiceEnabled;
              setVoiceEnabled(next);
              if (next) {
                playOrderAlertChime();
                if ("speechSynthesis" in window) {
                  window.speechSynthesis.cancel();
                  window.speechSynthesis.speak(new SpeechSynthesisUtterance("Voice pickup announcements enabled"));
                }
              }
            }}
          >
            {voiceEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
            {voiceEnabled ? "Voice ON" : "Voice OFF"}
          </Button>

          <Button variant="secondary" size="sm" onClick={toggleFullscreen} title="Toggle Fullscreen TV Mode">
            {isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
            {isFullscreen ? "Exit Fullscreen" : "Fullscreen"}
          </Button>
        </div>
      </div>

      {boardError && !board && (
        <div className="rounded-2xl border border-red-500/50 bg-red-950/60 px-5 py-3 text-sm text-red-200">
          Unable to load live pickup display from server. Retrying automatically...
        </div>
      )}
      {boardLoading && !board && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 px-5 py-3 text-sm text-slate-300">
          Connecting to live cafeteria pickup display...
        </div>
      )}

      {latestReadyBanner && (
        <div className="rounded-2xl border-2 border-emerald-400 bg-emerald-600/95 px-6 py-4 text-center text-xl md:text-3xl font-black tracking-wide text-white shadow-xl animate-pulse">
          {latestReadyBanner}
        </div>
      )}

      {/* PRIMARY DUAL-COUNTER READY FOR PICKUP DISPLAY (Strictly Zero PII) */}
      <div
        className={`grid flex-1 gap-5 ${
          counterColumns.length <= 2 ? "md:grid-cols-2" : "md:grid-cols-2 xl:grid-cols-3"
        }`}
      >
        {counterColumns.map((col, idx) => (
          <section
            key={`${col.canteen_name}:${col.counter_code}`}
            aria-label={`${col.counter_name} Ready Tokens`}
            className={`rounded-3xl border-2 p-5 flex flex-col ${
              idx % 2 === 0
                ? "border-emerald-500/60 bg-emerald-950/35"
                : "border-sky-400/60 bg-sky-950/30"
            }`}
          >
            <div className="mb-4 flex items-center justify-between gap-2 border-b border-white/10 pb-3">
              <div>
                <div className="text-xs font-extrabold uppercase tracking-widest text-emerald-300">
                  COLLECT AT {col.counter_code}
                </div>
                <h2 className="text-2xl md:text-3xl font-black tracking-tight text-white">
                  {col.counter_name}
                </h2>
              </div>
              <div className="flex items-center gap-2">
                <span className="rounded-full bg-emerald-500/20 border border-emerald-400/40 px-3.5 py-1 text-sm font-black text-emerald-200">
                  {col.ready_tokens.length} READY
                </span>
                <span className="rounded-full bg-amber-500/15 border border-amber-400/30 px-2.5 py-1 text-xs font-bold text-amber-200">
                  {col.preparing_count} In Queue
                </span>
              </div>
            </div>

            {col.ready_tokens.length === 0 ? (
              <div className="flex-1 flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/15 p-10 text-center text-sm text-slate-400">
                <CheckCircle2 className="h-8 w-8 mb-2 text-slate-600" />
                No READY tokens waiting at {col.counter_name} right now.
              </div>
            ) : (
              <div className="grid grid-cols-2 lg:grid-cols-2 xl:grid-cols-3 gap-4 content-start">
                {col.ready_tokens.map((t) => (
                  <ReadyTokenTile key={`${col.counter_code}:${t.token_code}`} t={t} />
                ))}
              </div>
            )}
          </section>
        ))}
      </div>

      {/* BOTTOM STRIPS: IN KITCHEN QUEUE & RECENTLY COLLECTED */}
      <div className="grid gap-5 lg:grid-cols-12">
        <section
          aria-label="In Kitchen Queue Tokens"
          className="lg:col-span-7 rounded-2xl border border-amber-500/30 bg-slate-900/80 p-4"
        >
          <div className="mb-3 flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm md:text-base font-black uppercase tracking-wider text-amber-400">
              <Clock className="h-4 w-4" /> Preparing in Kitchen
            </h3>
            <span className="rounded-full bg-amber-500/20 px-2.5 py-0.5 text-xs font-bold text-amber-300">
              {board?.now_preparing?.length || 0}
            </span>
          </div>
          {!board?.now_preparing?.length ? (
            <div className="rounded-xl border border-dashed border-slate-800 py-5 text-center text-xs text-slate-500">
              No tokens currently being prepared.
            </div>
          ) : (
            <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-6 gap-2.5">
              {board.now_preparing.slice(0, 18).map((t) => (
                <PreparingTokenPill key={`prep:${t.counter_code}:${t.token_code}`} t={t} />
              ))}
            </div>
          )}
        </section>

        <section
          aria-label="Recently Collected Tokens"
          className="lg:col-span-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-4"
        >
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm md:text-base font-black uppercase tracking-wider text-slate-300">
              Recently Collected
            </h3>
            <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs font-bold text-slate-300">
              {board?.recently_collected?.length || 0}
            </span>
          </div>
          {!board?.recently_collected?.length ? (
            <div className="rounded-xl border border-dashed border-slate-800 py-5 text-center text-xs text-slate-500">
              Collected tokens appear here briefly after pickup scan.
            </div>
          ) : (
            <div className="grid grid-cols-3 sm:grid-cols-4 gap-2.5">
              {board.recently_collected.slice(0, 12).map((t) => (
                <CollectedTokenPill key={`col:${t.counter_code}:${t.token_code}`} t={t} />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
