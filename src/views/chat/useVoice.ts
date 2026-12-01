import { useEffect, useRef, useState } from "react";
import { VOICE_MAX_SECONDS, voiceCancel, voicePreview, voiceStart, voiceStop } from "../../utils/backend";
import { errorText } from "../../utils/chat";
import { getLanguage, useT } from "../../utils/i18n";

type T = ReturnType<typeof useT>;
export type VoiceState = "idle" | "recording" | "recognizing";

// Pause between live voice previews; each one transcribes the whole recording so far.
const LIVE_VOICE_MS = 700;

type Options = {
  t: T;
  /** Show the words heard so far while recording. */
  liveText: boolean;
  /** The speech model's language code from Settings; "" follows Steam's language. */
  language: string;
  /** A turn is running or a message is on its way: talking waits. */
  blocked: boolean;
  send: (text: string) => Promise<void>;
  /** Voice problems ("didn't catch that") show briefly above the talk button, not in the chat. */
  notify: (text: string | null) => void;
};

/** Push-to-talk: talk() starts listening, talk() again sends the words, discard() drops them. */
export function useVoice({ t, liveText, language, blocked, send, notify }: Options) {
  const [voice, setVoice] = useState<VoiceState>("idle");
  // The recording's start; the bar's clock and waveform tick in LiveWaveform, not here,
  // so the chat does not re-render with them.
  const [recordSince, setRecordSince] = useState<number | null>(null);
  // Words heard so far while recording, when live voice text is on.
  const [heard, setHeard] = useState("");
  const recording = useRef(false);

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
      // Unless Settings names a language, speech is expected in Steam's: Chinese for a Chinese interface, else detected.
      const started = await voiceStart(language || (getLanguage().startsWith("zh") ? "zh" : "auto"));
      if (!started.ok) {
        notify(started.error === "not_installed" ? t("voiceUnavailable") : errorText(t, started, "voiceError"));
        return;
      }
      recording.current = true;
      setHeard("");
      setRecordSince(Date.now());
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

  // The backend ends the recorder at the limit itself; stop here too, so the words still arrive.
  const talkRef = useRef(talk);
  talkRef.current = talk;
  useEffect(() => {
    if (voice !== "recording" || recordSince === null) return;
    const timer = setTimeout(() => { void talkRef.current(); }, Math.max(0, recordSince + VOICE_MAX_SECONDS * 1000 - Date.now()));
    return () => clearTimeout(timer);
  }, [voice, recordSince]);

  return { voice, heard, recordSince, talk, discard };
}
