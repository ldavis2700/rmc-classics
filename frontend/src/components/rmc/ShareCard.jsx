import { useEffect, useMemo, useRef, useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { Share2, Copy, Trophy } from "lucide-react";
import { toast } from "sonner";
import { sfx } from "@/lib/sound";
import { share, haptic } from "@/lib/native";
import { publicGameShareUrl } from "@/lib/routes";

export default function ShareCard({ open, onClose, game, won, statLabel, statValue, xpGained, challengeCompleted, newlyUnlockedBadges = [], freezeUsed = false }) {
  const [copied, setCopied] = useState(false);
  const [pending, setPending] = useState(false);
  const inFlight = useRef(false);
  const session = useRef({ active: false });
  const copyTimer = useRef(null);

  const shareText = useMemo(() => {
    const verdict = won ? "just won" : "just played";
    const stat = statValue != null ? ` · ${statLabel}: ${statValue}` : "";
    return `I ${verdict} ${game?.name} on RMC CLASSICS${stat} 🎮\nPlay every childhood classic on RMC CLASSICS.`;
  }, [game, won, statLabel, statValue]);

  const shareUrl = publicGameShareUrl(game?.path);
  const hasGame = Boolean(game);

  // Closing a dialog cannot cancel a platform share sheet or clipboard promise.
  // Keep its lock until it settles, but discard feedback for the old result.
  const invalidateSession = () => {
    session.current.active = false;
    clearTimeout(copyTimer.current);
    copyTimer.current = null;
  };

  useEffect(() => {
    session.current = { active: open && hasGame };
    setCopied(false);
    setPending(inFlight.current);
    return invalidateSession;
  }, [open, shareText, shareUrl, hasGame]);

  const closeDialog = () => {
    invalidateSession();
    onClose();
  };

  const runAction = async (copy) => {
    if (!session.current.active || inFlight.current) return;
    const current = session.current;
    const isCurrent = () => current.active && session.current === current;
    inFlight.current = true;
    setPending(true);
    clearTimeout(copyTimer.current);
    copyTimer.current = null;
    setCopied(false);
    try {
      sfx.click();
      if (copy) {
        await navigator.clipboard.writeText(`${shareText}\n${shareUrl}`);
        if (!isCurrent()) return;
        setCopied(true);
        const timer = setTimeout(() => {
          if (isCurrent() && copyTimer.current === timer) setCopied(false);
        }, 1600);
        copyTimer.current = timer;
        toast.success("Copied to clipboard");
      } else {
        haptic("light");
        const ok = await share({ title: "RMC CLASSICS", text: shareText, url: shareUrl });
        if (!isCurrent()) return;
        if (ok === true) toast.success("Result shared or copied");
        if (ok === false) toast.error("Couldn't share or copy your result. Try the Copy button.");
      }
    } catch {
      if (isCurrent()) toast.error(copy ? "Couldn't copy" : "Couldn't share or copy your result. Try the Copy button.");
    } finally {
      inFlight.current = false;
      if (session.current.active) setPending(false);
    }
  };

  const doShare = () => runAction(false);
  const copyText = () => runAction(true);

  if (!game) return null;

  return (
    <Dialog open={open} onOpenChange={(nextOpen) => { if (!nextOpen) closeDialog(); }}>
      <DialogContent className="max-w-md border-white/10 bg-[#16152b] text-white sm:rounded-3xl" data-testid="share-card-modal">
        <DialogHeader className="sr-only">
          <DialogTitle>Share your result</DialogTitle>
          <DialogDescription>Share your {game.name} result with friends.</DialogDescription>
        </DialogHeader>
        <div className="relative overflow-hidden rounded-2xl border-2 p-6" style={{ borderColor: `${game.color}88` }}>
          <div
            className="pointer-events-none absolute -right-16 -top-16 h-40 w-40 rounded-full opacity-50 blur-3xl"
            style={{ backgroundColor: game.color }}
          />
          <div className="relative">
            <p className="font-pixel text-xs" style={{ color: game.accent }}>
              // RMC CLASSICS
            </p>
            <h2 className="mt-2 font-display text-3xl font-black uppercase leading-none tracking-tight">
              {won ? "Victory!" : "Nice run"}
            </h2>
            <p className="mt-2 text-sm text-[#a3a1c6]">{game.name} — {game.tagline}</p>

            <div className="mt-6 grid grid-cols-2 gap-3">
              <div className="rounded-xl border border-white/10 bg-black/30 p-3">
                <div className="font-pixel text-[10px] uppercase tracking-widest text-[#a3a1c6]">Result</div>
                <div className="mt-1 font-display text-lg font-black" style={{ color: won ? "#39FF14" : "#a3a1c6" }}>
                  {won ? "WIN" : "PLAYED"}
                </div>
              </div>
              {statValue != null && (
                <div className="rounded-xl border border-white/10 bg-black/30 p-3">
                  <div className="font-pixel text-[10px] uppercase tracking-widest text-[#a3a1c6]">{statLabel}</div>
                  <div className="mt-1 font-pixel text-2xl" style={{ color: game.accent }}>{statValue}</div>
                </div>
              )}
              {xpGained ? (
                <div className="rounded-xl border border-white/10 bg-black/30 p-3">
                  <div className="font-pixel text-[10px] uppercase tracking-widest text-[#a3a1c6]">XP earned</div>
                  <div className="mt-1 font-pixel text-2xl text-neon-yellow">+{xpGained}</div>
                </div>
              ) : null}
              {challengeCompleted && (
                <div className="col-span-2 flex items-center gap-2 rounded-xl border border-neon-yellow/40 bg-neon-yellow/10 p-3">
                  <Trophy className="h-4 w-4 text-neon-yellow" />
                  <span className="text-sm font-semibold text-neon-yellow">Daily Challenge complete!</span>
                </div>
              )}
              {freezeUsed && (
                <div className="col-span-2 flex items-center gap-2 rounded-xl border border-neon-cyan/40 bg-neon-cyan/10 p-3">
                  <span className="text-sm font-semibold text-neon-cyan">
                    ❄ Streak freeze used — your streak is safe!
                  </span>
                </div>
              )}
              {newlyUnlockedBadges.length > 0 && (
                <div className="col-span-2 rounded-xl border border-neon-pink/40 bg-neon-pink/10 p-3" data-testid="share-badges">
                  <div className="mb-2 font-pixel text-[10px] uppercase tracking-widest text-neon-pink">
                    // NEW BADGES
                  </div>
                  <div className="flex flex-wrap gap-3">
                    {newlyUnlockedBadges.map((b) => (
                      <div key={b.id} className="flex items-center gap-2" data-testid={`share-badge-${b.id}`}>
                        <div
                          className="grid h-9 w-9 place-items-center rounded-lg border-2 text-lg"
                          style={{
                            backgroundColor: `${b.color}22`,
                            borderColor: `${b.color}88`,
                            boxShadow: `0 0 14px ${b.color}55`,
                          }}
                        >
                          {b.icon}
                        </div>
                        <div>
                          <div className="text-xs font-bold text-white">{b.name}</div>
                          <div className="text-[10px] text-[#a3a1c6]">{b.desc}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="mt-6 flex flex-col gap-2 sm:flex-row">
              <button
                type="button"
                onClick={doShare}
                disabled={pending}
                aria-busy={pending}
                data-testid="share-native-btn"
                className="btn-arcade flex-1 rounded-2xl px-4 py-3 text-sm font-black"
              >
                <Share2 className="mr-2 inline h-4 w-4" /> Share
              </button>
              <button
                type="button"
                onClick={copyText}
                disabled={pending}
                aria-busy={pending}
                data-testid="share-copy-btn"
                className="btn-arcade btn-arcade-cyan flex-1 rounded-2xl px-4 py-3 text-sm font-black"
              >
                <Copy className="mr-2 inline h-4 w-4" /> {copied ? "Copied" : "Copy"}
              </button>
            </div>
            <button
              type="button"
              onClick={() => { sfx.click(); closeDialog(); }}
              data-testid="share-close-btn"
              className="mt-3 w-full rounded-full border border-white/10 bg-white/5 px-4 py-2 text-xs uppercase tracking-widest text-[#a3a1c6] hover:text-white"
            >
              Close
            </button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

