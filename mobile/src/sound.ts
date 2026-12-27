// Web dashboard ke 8 sound, wahi tone recipe se bane WAV
// (booking/pop/success/approval/handoff/error/order/report).
// Default ON, More se band ho sakta hai aur choice save rehti hai.
// Sound fail ho to UI kabhi na ruke.
//
// 27 Dec 2026 fix — phone par kuch sunai nahi de raha tha, teen wajah:
// 1. playsInSilentMode false tha: Android par ringer silent/vibrate
//    ho to playback dab jata hai (expo-audio docs). Ab true hai.
// 2. WAV ka peak sirf 0.07-0.15 tha, phone speaker par na ke barabar.
//    Files normalize karke peak ~0.85 kar diya, tone wahi hai.
// 3. Player bante hi seekTo(0) await hota tha; load se pehle seek
//    fail ho to catch me play() tak baat pahunchti hi nahi thi.
//    Ab players pehle se bane rehte hain aur seek fail ho tab bhi
//    play() chalega.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio';

export type SoundName =
  | 'booking'
  | 'pop'
  | 'success'
  | 'approval'
  | 'handoff'
  | 'error'
  | 'order'
  | 'report';

const SOURCES: Record<SoundName, number> = {
  booking: require('../assets/sounds/booking.wav'),
  pop: require('../assets/sounds/pop.wav'),
  success: require('../assets/sounds/success.wav'),
  approval: require('../assets/sounds/approval.wav'),
  handoff: require('../assets/sounds/handoff.wav'),
  error: require('../assets/sounds/error.wav'),
  order: require('../assets/sounds/order.wav'),
  report: require('../assets/sounds/report.wav'),
};

const KEY = 'm7.sound_on';
let soundOn = true;
let loaded = false;
const players = new Map<SoundName, AudioPlayer>();

function getPlayer(name: SoundName): AudioPlayer {
  let player = players.get(name);
  if (!player) {
    player = createAudioPlayer(SOURCES[name]);
    player.volume = 1;
    players.set(name, player);
  }
  return player;
}

async function ensureLoaded(): Promise<void> {
  if (loaded) return;
  loaded = true;
  try {
    const saved = await AsyncStorage.getItem(KEY);
    if (saved === 'off') soundOn = false;
    if (saved === 'on') soundOn = true;
  } catch {
    // Default ON, web jaisa.
  }
  try {
    await setAudioModeAsync({
      playsInSilentMode: true,
      interruptionMode: 'mixWithOthers',
      shouldPlayInBackground: false,
    });
  } catch {
    // ignore
  }
  // Saare player pehle se bana lo taaki pehli baar bhi turant baje.
  try {
    (Object.keys(SOURCES) as SoundName[]).forEach(getPlayer);
  } catch {
    // ignore
  }
}

export async function isSoundOn(): Promise<boolean> {
  await ensureLoaded();
  return soundOn;
}

export async function setSoundOn(on: boolean): Promise<void> {
  soundOn = on;
  loaded = true;
  try {
    await AsyncStorage.setItem(KEY, on ? 'on' : 'off');
  } catch {
    // ignore
  }
  if (on) void playSound('success', true);
}

export async function playSound(name: SoundName, force = false): Promise<void> {
  try {
    await ensureLoaded();
    if (!soundOn && !force) return;
    const player = getPlayer(name);
    player.volume = 1;
    // Dobara bajane ke liye shuru par le jao, lekin seek fail ho
    // (player abhi load ho raha ho) tab bhi play zaroor chalao.
    try {
      if (player.isLoaded) await player.seekTo(0);
    } catch {
      // ignore — play phir bhi chalega
    }
    player.play();
  } catch {
    // Sound fail ho to UI kabhi na ruke (web niyam).
  }
}
