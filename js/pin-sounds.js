import { readPreferences } from "./settings.js";

const digitTone = { delay: 0, duration: .045, start: 780, end: 620, volume: .055 };
const rejectionTones = [
  { delay: 0, duration: .09, start: 310, end: 255, volume: .085 },
  { delay: .085, duration: .12, start: 250, end: 168, volume: .075 },
];
let enabled = readPreferences().effects !== false;
let context;
let output;
let revision = 0;

function prepareAudio() {
  if (context) return context;
  const AudioContext = window.AudioContext ?? window.webkitAudioContext;
  if (!AudioContext) return;
  try {
    const audio = new AudioContext();
    const bus = audio.createGain();
    bus.connect(audio.destination);
    context = audio;
    output = bus;
    return context;
  } catch {
    // PIN entry still works on browsers without Web Audio.
  }
}

function prepareOnInteraction(event) {
  if (!event.isTrusted || !enabled || context?.state === "running") return;
  const audio = prepareAudio();
  if (audio && audio.state !== "running") void audio.resume().catch(() => {});
}

// Let a keyboard or touch gesture unlock playback before the first gamepad digit.
window.addEventListener("keydown", prepareOnInteraction, true);
window.addEventListener("pointerup", prepareOnInteraction, true);

function playTone(audio, at, { delay, duration, start, end, volume }) {
  const begins = at + delay;
  const ends = begins + duration;
  const oscillator = audio.createOscillator();
  const envelope = audio.createGain();
  oscillator.type = "triangle";
  oscillator.frequency.setValueAtTime(start, begins);
  oscillator.frequency.exponentialRampToValueAtTime(end, ends);
  envelope.gain.setValueAtTime(.001, begins);
  envelope.gain.linearRampToValueAtTime(volume, begins + .004);
  envelope.gain.exponentialRampToValueAtTime(.001, ends);
  oscillator.connect(envelope);
  envelope.connect(output);
  oscillator.onended = () => {
    oscillator.disconnect();
    envelope.disconnect();
  };
  oscillator.start(begins);
  oscillator.stop(ends);
}

function play(tones) {
  if (!enabled) return;
  const audio = prepareAudio();
  if (!audio) return;
  const started = performance.now();
  const request = revision;
  function schedule() {
    if (!enabled || revision !== request || audio.state !== "running" || performance.now() - started > 200) return;
    const now = audio.currentTime;
    for (const tone of tones) playTone(audio, now, tone);
  }
  if (audio.state === "running") schedule();
  else void audio.resume().then(schedule).catch(() => {});
}

export function setPinSoundsEnabled(value) {
  if (enabled === value) return;
  enabled = value;
  revision++;
  if (output) output.gain.setValueAtTime(enabled ? 1 : 0, context.currentTime);
}

export function playPinDigit() {
  play([digitTone]);
}

export function playInvalidPin() {
  play(rejectionTones);
}
