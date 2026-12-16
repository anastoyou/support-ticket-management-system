import { useEffect, useRef, useState } from "react";
import { useSelector } from "react-redux";
import { Mic, Square, Save, Trash2, Loader2, Languages } from "lucide-react";
import type { RootState } from "./store";

type Entry = {
    id: string;
    createdAt: string;
    duration: number;
    language: string;
    original: string;
    english: string;
    audioUrl?: string; // only exists during the session
};

type SavedEntry = Omit<Entry, "audioUrl">;

const STORAGE_KEY = "speech_saved_entries";
const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000/api";

const loadSaved = (): SavedEntry[] => {
    try {
        return JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    } catch {
        return [];
    }
};

export default function Test() {
    const { token } = useSelector((state: RootState) => state.auth);

    const recorderRef = useRef<MediaRecorder | null>(null);
    const streamRef = useRef<MediaStream | null>(null);
    const chunksRef = useRef<Blob[]>([]);
    const startedAtRef = useRef(0);
    const timerRef = useRef<number | null>(null);

    const [recording, setRecording] = useState(false);
    const [seconds, setSeconds] = useState(0);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");

    const [current, setCurrent] = useState<Entry | null>(null);
    const [history, setHistory] = useState<Entry[]>([]); // session history
    const [saved, setSaved] = useState<SavedEntry[]>(loadSaved); // localStorage

    useEffect(() => {
        return () => {
            if (timerRef.current) clearInterval(timerRef.current);
            streamRef.current?.getTracks().forEach((t) => t.stop());
        };
    }, []);

    // Send audio to the local backend (faster-whisper, model stored in backend/models)
    const transcribe = async (blob: Blob) => {
        const form = new FormData();
        form.append("audio", blob, "recording.webm");

        const res = await fetch(`${API_URL}/common/speech/transcribe/`, {
            method: "POST",
            headers: { Authorization: `Token ${token}` },
            body: form,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `Server error ${res.status}`);
        return data as { language: string; original: string; english: string };
    };

    const startRecording = async () => {
        setError("");
        try {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            streamRef.current = stream;

            const recorder = new MediaRecorder(stream);
            chunksRef.current = [];
            recorder.ondataavailable = (e) => e.data.size && chunksRef.current.push(e.data);
            recorder.onstop = handleStop;

            recorderRef.current = recorder;
            recorder.start();
            startedAtRef.current = Date.now();
            setSeconds(0);
            timerRef.current = window.setInterval(
                () => setSeconds(Math.round((Date.now() - startedAtRef.current) / 1000)),
                250
            );
            setRecording(true);
        } catch {
            setError("Microphone access was denied or is not available.");
        }
    };

    const stopRecording = () => {
        recorderRef.current?.stop();
        streamRef.current?.getTracks().forEach((t) => t.stop());
        if (timerRef.current) clearInterval(timerRef.current);
        setRecording(false);
    };

    const handleStop = async () => {
        const blob = new Blob(chunksRef.current, { type: recorderRef.current?.mimeType || "audio/webm" });
        const duration = Math.round((Date.now() - startedAtRef.current) / 1000);
        setBusy(true);
        try {
            const result = await transcribe(blob);
            const entry: Entry = {
                id: crypto.randomUUID(),
                createdAt: new Date().toISOString(),
                duration,
                language: result.language,
                original: result.original,
                english: result.english,
                audioUrl: URL.createObjectURL(blob),
            };
            setCurrent(entry);
            setHistory((h) => [entry, ...h]);
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setBusy(false);
        }
    };

    const persist = (next: SavedEntry[]) => {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
        setSaved(next);
    };

    const saveEntry = (entry: Entry) => {
        const { audioUrl: _omit, ...plain } = entry;
        persist([plain, ...saved.filter((s) => s.id !== entry.id)]);
    };

    const deleteSaved = (id: string) => persist(saved.filter((s) => s.id !== id));

    const isSaved = (id: string) => saved.some((s) => s.id === id);
    const fmt = (iso: string) => new Date(iso).toLocaleTimeString();

    const card = "bg-surface-container border border-outline-variant rounded-xl p-4";

    return (
        <div className="max-w-3xl mx-auto p-6 space-y-5 text-on-surface">
            <div>
                <h1 className="text-xl font-semibold tracking-tight">Speech to Text</h1>
                <p className="text-xs text-on-surface-variant">
                    Records from your microphone, auto-detects the language (English, Malayalam, Arabic, Hindi and more)
                    and translates to English. Uses the Whisper model stored in the project backend — no paid API.
                </p>
            </div>

            {/* Recorder */}
            <div className={card}>
                {!recording ? (
                    <button
                        onClick={startRecording}
                        disabled={busy}
                        className="flex items-center gap-2 px-4 py-2 rounded-lg bg-primary text-on-primary text-sm font-medium disabled:opacity-50"
                    >
                        <Mic size={16} /> Start recording
                    </button>
                ) : (
                    <button
                        onClick={stopRecording}
                        className="flex items-center gap-2 px-4 py-2 rounded-lg bg-error text-on-error text-sm font-medium"
                    >
                        <Square size={16} /> Stop ({seconds}s)
                    </button>
                )}

                {busy && (
                    <p className="mt-3 text-xs text-on-surface-variant flex items-center gap-1">
                        <Loader2 size={14} className="animate-spin" /> Transcribing and translating…
                    </p>
                )}
                {error && (
                    <p className="mt-3 text-xs px-3 py-2 rounded-lg bg-error-container text-on-error-container">
                        {error}
                    </p>
                )}
            </div>

            {/* Result */}
            {current && (
                <div className={card}>
                    <div className="flex items-center justify-between mb-3">
                        <span className="text-xs font-medium text-on-surface-variant flex items-center gap-1">
                            <Languages size={14} /> Detected: {current.language}
                        </span>
                        <button
                            onClick={() => saveEntry(current)}
                            disabled={isSaved(current.id)}
                            className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-primary text-on-primary text-xs font-medium disabled:opacity-50"
                        >
                            <Save size={14} /> {isSaved(current.id) ? "Saved" : "Save"}
                        </button>
                    </div>

                    <p className="text-xs font-medium text-on-surface-variant">English</p>
                    <p className="text-base mb-3 whitespace-pre-wrap">{current.english || "(no speech detected)"}</p>

                    <p className="text-xs font-medium text-on-surface-variant">
                        Original ({current.language})
                    </p>
                    <p className="text-sm text-on-surface-variant whitespace-pre-wrap" dir="auto">
                        {current.original || "(no speech detected)"}
                    </p>
                </div>
            )}

            {/* Session history */}
            <div className={card}>
                <h2 className="text-sm font-semibold mb-2">Session history ({history.length})</h2>
                {history.length === 0 && (
                    <p className="text-xs text-on-surface-variant">Recordings from this session appear here.</p>
                )}
                <div className="space-y-3">
                    {history.map((h) => (
                        <div key={h.id} className="border-t border-outline-variant pt-3">
                            <div className="flex items-center justify-between text-xs text-on-surface-variant">
                                <span>
                                    {fmt(h.createdAt)} · {h.duration}s · {h.language}
                                </span>

                                ..
                                .
                                .
                                .
                                .
                                .
                                .
                                .
                                .                                <div className="flex items-center gap-3">
                                    <button onClick={() => setCurrent(h)} className="text-primary">View</button>
                                    <button
                                        onClick={() => saveEntry(h)}
                                        disabled={isSaved(h.id)}
                                        className="text-primary disabled:opacity-50"
                                    >
                                        {isSaved(h.id) ? "Saved" : "Save"}
                                    </button>
                                </div>
                            </div>
                            {h.audioUrl && <audio controls src={h.audioUrl} className="w-full mt-2 h-8" />}
                            <p className="text-sm mt-2">{h.english || h.original}</p>
                        </div>
                    ))}
                </div>
            </div>

            {/* Saved in localStorage */}
            <div className={card}>
                <h2 className="text-sm font-semibold mb-2">Saved in local storage ({saved.length})</h2>
                {saved.length === 0 && (
                    <p className="text-xs text-on-surface-variant">Press Save on a result to keep it here.</p>
                )}
                <div className="space-y-3">
                    {saved.map((s) => (
                        <div key={s.id} className="border-t border-outline-variant pt-3">
                            <div className="flex items-center justify-between text-xs text-on-surface-variant">
                                <span>
                                    {new Date(s.createdAt).toLocaleString()} · {s.language}
                                </span>
                                <button onClick={() => deleteSaved(s.id)} className="text-error" aria-label="Delete">
                                    <Trash2 size={14} />
                                </button>
                            </div>
                            <p className="text-sm mt-2 whitespace-pre-wrap">{s.original}</p>
                            <p className="text-sm mt-1 text-on-surface-variant whitespace-pre-wrap">
                                EN: {s.english}
                            </p>
                        </div>
                    ))}
                </div>
            </div>
        </div>
    );
}
