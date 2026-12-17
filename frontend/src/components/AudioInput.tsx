import React, { useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import { Loader2, Mic, Pause, Play, Square, X } from 'lucide-react';
import type { RootState } from '@/store';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const defaultInputCls = "w-full bg-surface-container border border-outline-variant text-on-surface text-xs rounded px-3 py-2 focus:outline-none focus:border-primary disabled:opacity-50 disabled:cursor-not-allowed transition-colors placeholder:text-on-surface-variant/60";
const iconBtnCls = "h-6 min-w-6 px-1 flex items-center justify-center gap-1 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

interface AudioInputProps {
  value: string;
  onChange: (value: string) => void;
  /** Render a textarea instead of a single-line input. */
  multiline?: boolean;
  rows?: number;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  maxLength?: number;
  id?: string;
  name?: string;
  /** Replaces the default input classes, to match the surrounding form. */
  className?: string;
  containerClassName?: string;
}

type Status = 'idle' | 'starting' | 'recording' | 'transcribing';

const formatTime = (secs: number) => `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;

const micErrorMessage = (err: unknown) => {
  const name = err instanceof DOMException ? err.name : '';
  if (name === 'NotAllowedError') return 'Microphone access denied. Please check permissions.';
  if (name === 'NotFoundError') return 'No microphone found on this device.';
  if (name === 'NotReadableError') return 'Your microphone is in use by another app.';
  return 'Failed to start recording.';
};

/**
 * Normal text input with a mic. Speech in any language is translated to English by the
 * local Whisper endpoint and appended to whatever text is already there.
 */
export const AudioInput: React.FC<AudioInputProps> = ({
  value,
  onChange,
  multiline = false,
  rows = 3,
  placeholder,
  disabled = false,
  required = false,
  maxLength,
  id,
  name,
  className,
  containerClassName = 'w-full',
}) => {
  const { token } = useSelector((state: RootState) => state.auth);

  const [status, setStatus] = useState<Status>('idle');
  const [seconds, setSeconds] = useState(0);
  const [recording, setRecording] = useState<{ blob: Blob; url: string } | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [error, setError] = useState('');
  const [canRetry, setCanRetry] = useState(false);

  const fieldRef = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const playerRef = useRef<HTMLAudioElement>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const requestRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(false);

  // Transcription is async: always append to the newest text, not the text at record time.
  const latestRef = useRef({ value, onChange });
  useEffect(() => {
    latestRef.current = { value, onChange };
  });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestRef.current?.abort();
      const recorder = recorderRef.current;
      if (recorder && recorder.state !== 'inactive') recorder.stop();
      recorder?.stream.getTracks().forEach(t => t.stop());
    };
  }, []);

  useEffect(() => {
    if (status !== 'recording') return;
    const startedAt = Date.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - startedAt) / 1000)), 250);
    return () => clearInterval(timer);
  }, [status]);

  useEffect(() => {
    if (!recording) return;
    return () => URL.revokeObjectURL(recording.url);
  }, [recording]);

  const transcribe = async (blob: Blob) => {
    const controller = new AbortController();
    requestRef.current = controller;
    setError('');
    setCanRetry(false);
    setStatus('transcribing');
    try {
      const form = new FormData();
      form.append('audio', blob, blob.type.includes('mp4') ? 'recording.mp4' : 'recording.webm');
      const res = await fetch(`${API_URL}/common/speech/transcribe/`, {
        method: 'POST',
        headers: { Authorization: `Token ${token}` },
        body: form,
        signal: controller.signal,
      });
      const data = await res.json().catch(() => ({}));
      if (controller.signal.aborted) return;
      if (!res.ok) throw new Error(data.detail || `Server error ${res.status}`);

      const spoken = String(data.english || '').trim();
      if (!spoken) {
        setError('No speech detected.');
      } else {
        const { value: text, onChange: emit } = latestRef.current;
        const next = text.trim() ? `${text.trimEnd()} ${spoken}` : spoken;
        emit(maxLength ? next.slice(0, maxLength) : next);
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err instanceof Error ? err.message : 'Transcription failed.');
      setCanRetry(true);
    }
    setStatus('idle');
  };

  const startRecording = async () => {
    setError('');
    setCanRetry(false);
    playerRef.current?.pause();

    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Recording needs HTTPS (or localhost) and a supported browser.');
      return;
    }

    setStatus('starting');
    let stream: MediaStream | null = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const activeStream = stream;
      if (!mountedRef.current) {
        activeStream.getTracks().forEach(t => t.stop());
        return;
      }

      const recorder = new MediaRecorder(activeStream);
      const chunks: Blob[] = [];
      recorder.ondataavailable = e => {
        if (e.data.size) chunks.push(e.data);
      };
      // Also fires by itself if the microphone is unplugged mid-recording.
      recorder.onstop = () => {
        activeStream.getTracks().forEach(t => t.stop());
        if (!mountedRef.current) return;
        const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
        if (!blob.size) {
          setStatus('idle');
          setError('Nothing was recorded. Please try again.');
          return;
        }
        setIsPlaying(false);
        setRecording({ blob, url: URL.createObjectURL(blob) });
        void transcribe(blob);
      };

      recorderRef.current = recorder;
      recorder.start();
      setSeconds(0);
      setStatus('recording');
    } catch (err) {
      stream?.getTracks().forEach(t => t.stop());
      setStatus('idle');
      setError(micErrorMessage(err));
    }
  };

  const stopRecording = () => {
    if (recorderRef.current?.state === 'recording') recorderRef.current.stop();
  };

  const togglePlayback = () => {
    const player = playerRef.current;
    if (!player) return;
    if (player.paused) player.play().catch(() => setError('Could not play the recording.'));
    else player.pause();
  };

  const clearAll = () => {
    requestRef.current?.abort();
    playerRef.current?.pause();
    setIsPlaying(false);
    setRecording(null);
    setError('');
    setCanRetry(false);
    setStatus('idle');
    onChange('');
    fieldRef.current?.focus();
  };

  const isRecording = status === 'recording';
  const isBusy = status === 'starting' || status === 'transcribing';
  const showPlay = !!recording && !isRecording;
  const showClear = !disabled && !isRecording && status !== 'starting' && (!!value || !!recording);

  // Keep typed text clear of the buttons, whatever padding className sets.
  const buttonsWidth = isRecording ? 60 : 26 * (1 + Number(showPlay) + Number(showClear));

  const fieldProps = {
    ref: fieldRef,
    id,
    name,
    value,
    placeholder: isRecording ? 'Listening...' : status === 'transcribing' ? 'Transcribing...' : placeholder,
    disabled,
    required,
    maxLength,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(e.target.value),
    className: className || `${defaultInputCls}${multiline ? ' resize-none' : ''}`,
    style: { paddingRight: buttonsWidth + 10 },
  };

  return (
    <div className={containerClassName}>
      <div className="relative">
        {multiline ? <textarea {...fieldProps} rows={rows} /> : <input {...fieldProps} type="text" />}

        <div className={`absolute right-1.5 flex items-center gap-0.5 ${multiline ? 'top-1.5' : 'inset-y-0'}`}>
          {showPlay && (
            <button
              type="button"
              onClick={togglePlayback}
              className={iconBtnCls}
              title={isPlaying ? 'Pause recording' : 'Play recording'}
              aria-label={isPlaying ? 'Pause recording' : 'Play recording'}
            >
              {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
            </button>
          )}

          {showClear && (
            <button type="button" onClick={clearAll} className={iconBtnCls} title="Clear" aria-label="Clear text and recording">
              <X className="w-3.5 h-3.5" />
            </button>
          )}

          {isRecording ? (
            <button
              type="button"
              onClick={stopRecording}
              className="h-6 px-1.5 flex items-center gap-1 rounded bg-error text-on-error text-xs font-medium tabular-nums cursor-pointer"
              title="Stop recording"
              aria-label="Stop recording"
            >
              <Square className="w-3 h-3 fill-current" />
              {formatTime(seconds)}
            </button>
          ) : (
            <button
              type="button"
              onClick={startRecording}
              disabled={disabled || isBusy}
              className={iconBtnCls}
              title={status === 'transcribing' ? 'Transcribing...' : 'Speak to type'}
              aria-label={status === 'transcribing' ? 'Transcribing' : 'Speak to type'}
            >
              {isBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin text-primary" /> : <Mic className="w-3.5 h-3.5" />}
            </button>
          )}
        </div>
      </div>

      {recording && (
        <audio
          ref={playerRef}
          src={recording.url}
          className="hidden"
          onPlay={() => setIsPlaying(true)}
          onPause={() => setIsPlaying(false)}
          onEnded={() => setIsPlaying(false)}
        />
      )}

      {error && (
        <p role="alert" className="mt-1 text-xs text-error">
          {error}
          {canRetry && recording && (
            <button
              type="button"
              onClick={() => transcribe(recording.blob)}
              className="ml-2 font-medium text-primary hover:underline cursor-pointer"
            >
              Try again
            </button>
          )}
        </p>
      )}
    </div>
  );
};
