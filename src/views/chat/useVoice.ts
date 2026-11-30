import { useEffect, useRef, useState } from "react";
import { VOICE_MAX_SECONDS, voiceCancel, voiceLevels, voicePreview, voiceStart, voiceStop } from "../../utils/backend";
import { errorText } from "../../utils/chat";
import { getLanguage, useT } from "../../utils/i18n";

type T = ReturnType<typeof useT>;
export type VoiceState = "idle" | "recording" | "recognizing";

// Pause between live voice previews; each one transcribes the whole recording so far.
const LIVE_VOICE_MS = 700;
const LEVELS_MS = 120;

type Options = {
  t: T;
  /** Show the words heard so far while recording. */
  liveText: boolean;
  /** A turn is running or a message is on its way: talking waits. */
  blocked: boolean;
  send: (text: string) => Promise<void>;
  /** Voice problems ("didn't catch that") show briefly above the talk button, not in the chat. */
  notify: (text: string | null) => void;
};

/** Push-to-talk: talk() starts listening, talk() again sends the words, discard() drops them. */
export function useVoice({ t, liveText, blocked, send, notify }: Options) {
  const [voice, setVoice] = useState<VoiceState>("idle");
  const [recordSince, setRecordSince] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  // Words heard so far while recording, when live voice text is on.
  const [heard, setHeard] = useState("");
  const [levels, setLevels] = useState<number[]>([]);
  const recording = useRef(false);

  useEffect(() => {
    if (voice !== "recording") return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [voice]);

  // Live voice text: ask again only after each answer, so one preview runs at a time.
  useEffect(() => {
    if (voice !== "recording" || !liveText) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      const result = await voicePreview().catch(() => null);
      if (!active) return;
      if (result?.ok && result.value) setHeard(result.value);
      timer = setTimeout(() => { void poll(); }, LIVE_VOICE_MS);
    };
    timer = setTimeout(() => { void poll(); }, LIVE_VOICE_MS);
    return () => { active = false; clearTimeout(timer); };
  }, [voice, liveText]);

  // The recording bar's waveform follows the microphone; asked again only after each answer.
  useEffect(() => {
    if (voice !== "recording") { setLevels([]); return; }
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      const next = await voiceLevels().catch(() => null);
      if (!active) return;
      if (next) setLevels(next);
      timer = setTimeout(() => { void poll(); }, LEVELS_MS);
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [voice]);

  // Leaving the panel drops an unfinished recording; nothing is kept.
  useEffect(() => () => { if (recording.current) void voiceCancel(); }, []);

  const reset = () => {
    setVoice("idle");
    setHeard("");
    setRecordSince(null);
  };

  const talk = async () => {
    if (voice === "recognizing" || blocked) return;
    if (voice === "idle") {
      notify(null);
      // Speech is expected in Steam's language: Chinese for a Chinese interface, else detected.
      const started = await voiceStart(getLanguage().startsWith("zh") ? "zh" : "auto");
      if (!started.ok) {
        notify(started.error === "not_installed" ? t("voiceUnavailable") : errorText(t, started, "voiceError"));
        return;
      }
      recording.current = true;
      setHeard("");
      setRecordSince(Date.now());
      setNow(Date.now());
      setVoice("recording");
      return;
    }
    recording.current = false;
    setVoice("recognizing");
    const result = await voiceStop();
    reset();
    if (!result.ok) { notify(errorText(t, result, "voiceError")); return; }
    const words = result.value.trim();
    if (!words) { notify(t("voiceNothing")); return; }
    await send(words);
  };

  const discard = () => {
    if (voice !== "recording") return;
    recording.current = false;
    void voiceCancel();
    reset();
  };

  const listened = recordSince ? Math.max(0, Math.floor((now - recordSince) / 1000)) : 0;
  // The backend ends pw-record at the limit itself; stop here too, so the words still arrive.
  useEffect(() => {
    if (voice === "recording" && listened >= VOICE_MAX_SECONDS) void talk();
  }, [voice, listened]);

  return { voice, heard, levels, listened, talk, discard };
}
