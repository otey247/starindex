import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "@/state/stores";

interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

export function useConversationVoice(addText: (text: string) => void) {
  const browser = window as Window & {
    SpeechRecognition?: new () => Recognition;
    webkitSpeechRecognition?: new () => Recognition;
  };
  const recognize = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
  const recognition = useRef<Recognition | null>(null);
  const utterance = useRef<SpeechSynthesisUtterance | null>(null);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState<string | null>(null);
  const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

  const stopAll = useCallback(() => {
    const rec = recognition.current;
    recognition.current = null;
    if (rec) {
      rec.onresult = rec.onend = rec.onerror = null;
      rec.abort();
    }
    if (utterance.current) {
      utterance.current.onend = utterance.current.onerror = null;
      utterance.current = null;
      window.speechSynthesis.cancel();
    }
  }, []);
  useEffect(() => stopAll, [stopAll]);

  const dictate = () => {
    if (recognition.current) {
      recognition.current.stop();
      return;
    }
    if (!recognize) return;
    if (utterance.current) {
      window.speechSynthesis.cancel();
      utterance.current = null;
      setSpeaking(null);
    }
    const rec = new recognize();
    rec.lang = navigator.language || "en-US";
    rec.continuous = false;
    rec.interimResults = false;
    const finish = () => {
      if (recognition.current !== rec) return;
      recognition.current = null;
      setListening(false);
    };
    rec.onend = finish;
    rec.onerror = (event) => {
      finish();
      if (event.error !== "aborted") toast.error(event.error === "not-allowed" ? "Allow microphone access to dictate." : "Speech recognition couldn’t transcribe that. Try again or type your question.");
    };
    rec.onresult = (event) => {
      if (recognition.current !== rec) return;
      const transcript = Array.from(event.results).slice(event.resultIndex).filter((result) => result.isFinal)
        .map((result) => result[0].transcript).join(" ").trim();
      if (transcript) addText(transcript);
    };
    recognition.current = rec;
    try {
      rec.start();
      setListening(true);
    } catch {
      finish();
      toast.error("The browser couldn’t start dictation.");
    }
  };

  const read = (key: string, markdown: string) => {
    if (!canSpeak) return;
    const stop = speaking === key;
    window.speechSynthesis.cancel();
    utterance.current = null;
    setSpeaking(null);
    if (stop) return;
    const text = markdown.replace(/\[E\d+\]/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").trim();
    if (!text) return;
    const speech = new SpeechSynthesisUtterance(text);
    const finish = () => {
      if (utterance.current !== speech) return;
      utterance.current = null;
      setSpeaking(null);
    };
    speech.onend = finish;
    speech.onerror = finish;
    utterance.current = speech;
    setSpeaking(key);
    window.speechSynthesis.speak(speech);
  };

  return { canDictate: Boolean(recognize), canSpeak, listening, speaking, dictate, read, reset: () => {
    stopAll();
    setListening(false);
    setSpeaking(null);
  } };
}
