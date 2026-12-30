// Web dashboard ke 8 sound, wahi tone recipe se bane WAV
// (booking/pop/success/approval/handoff/error/order/report).
// Default ON, More se band ho sakta hai aur choice save rehti hai.
// Sound fail ho to UI kabhi na ruke, par error console me dikhega.
//
// 27 Dec 2026 Step 3 fix — Prakash ka phone proof: app reload ke
// baad pehla tab switch bajta tha, uske baad kabhi nahi.
// Wajah: ek hi AudioPlayer dobara istemal ho raha tha. Bajne ke
// baad player end par khada rehta hai; seekTo(0) + play() Android
// (Expo Go) par dobara nahi bajata tha — isliye sirf pehli baar
// awaaz aati thi. WAV format theek hai (PCM 16-bit, 44100 Hz,
// mono, peak ~0.85 naap kar verify kiya).
// Ilaaj: har baar naya player banao, bajne ke baad use hata do.
// Naya player hamesha shuru se bajta hai, replay wala jhanjhat hi
// nahi rehta. expo-audio SDK 58 types se verify: createAudioPlayer,
// player.play(), player.remove(), playbackStatusUpdate event me
// didJustFinish (Audio.types.d.ts).
//
// Audit3 hissa D — notification do awaaz band: ek hi notification
// par poll wala raasta bhi bajata tha aur push wala bhi, do
// awaaz ek saath aati thi. Ab ek hi naam ki awaaz 2.5 second ke
// andar dobara nahi bajegi (preview/force par rok nahi hai).
import AsyncStorage from '@react-native-async-storage/async-storage';
import { createAudioPlayer, setAudioModeAsync } from 'expo-audio';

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
let volume = 0.7;
let loaded = false;
let loading: Promise<void> | null = null;
const lastPlayedAt: Partial<Record<SoundName, number>> = {};
const DEDUPE_MS: Record<SoundName, number> = {
  booking: 2500,
  approval: 2500,
  handoff: 2500,
  order: 2500,
  report: 2500,
  error: 1200,
  success: 800,
  pop: 300,
};

async function ensureLoaded(): Promise<void> {
  if (loaded) return;
  if (loading) return loading;
  loading = (async () => {
    try {
      const saved = await AsyncStorage.getItem(KEY);
      if (saved === 'off') soundOn = false;
      if (saved === 'on') soundOn = true;
      const savedVol = await AsyncStorage.getItem('m7.sound_volume');
      if (savedVol && Number.isFinite(Number(savedVol))) {
        volume = Math.min(100, Math.max(0, Number(savedVol))) / 100;
      }
    } catch (e) {
      console.warn('[sound] choice padhna fail, default ON', e);
    }
    try {
      await setAudioModeAsync({
        playsInSilentMode: true,
        interruptionMode: 'mixWithOthers',
        shouldPlayInBackground: false,
      });
    } catch (e) {
      console.warn('[sound] audio mode set fail', e);
    }
    loaded = true;
  })();
  try {
    await loading;
  } finally {
    loading = null;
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
  } catch (e) {
    console.warn('[sound] choice save fail', e);
  }
  if (on) void playSound('success', true);
}

export async function setSoundVolume(v: number): Promise<void> {
  volume = Math.min(100, Math.max(0, v)) / 100;
  try {
    await AsyncStorage.setItem('m7.sound_volume', String(Math.round(volume * 100)));
  } catch (e) {
    console.warn('[sound] volume save fail', e);
  }
}

// 27 Dec 2026 preview fix — Settings ke 8 sound button tap par
// baj hi nahi rahe the. Trace: preview playSound(name, true) tha,
// lekin (1) volume sirf "Save changes" dabane par setSoundVolume
// se apply hota tha — stepper badlo, save na karo, to preview
// purane (kabhi 0) volume par bajta tha, matlab chup; (2) player
// bante hi play() kabhi-kabhi load se pehle pad jata tha.
// Ilaaj: preview ka alag raasta — sound OFF ho tab bhi baje (web
// par click par bajta tha), volume caller ke current % se lage,
// aur pehli koshish fail ho to ek baar phir try ho.
export async function previewSound(name: SoundName, volumePct?: number): Promise<void> {
  if (typeof volumePct === 'number' && Number.isFinite(volumePct)) {
    volume = Math.min(100, Math.max(0, volumePct)) / 100;
  }
  await playSound(name, true);
}

export async function playSound(name: SoundName, force = false): Promise<void> {
  try {
    await ensureLoaded();
    if (!soundOn && !force) return;
    // Do awaaz band: wahi notification poll + push dono se aaye
    // to dusri baar chup. Force (preview) par ye rok nahi hai.
    const now = Date.now();
    if (!force && now - (lastPlayedAt[name] ?? 0) < DEDUPE_MS[name]) {
      return;
    }
    lastPlayedAt[name] = now;
    // 27 Dec 2026 raat fix — preview phir bhi chup tha. Trace:
    // Expo Go me require() wala WAV Metro ke http URL se stream
    // hota hai; player bante hi play() load se pehle padta tha aur
    // chhota sound (0.2-1.1s) bina baje khatam/error ho jata tha,
    // JS me koi error bhi nahi aata tha. Ilaaj: downloadFirst se
    // file pehle local cache me aaye, isLoaded ke baad hi play ho,
    // aur status.error console me saaf dikhe. Har baar naya player
    // wala replay ilaaj waisa hi hai.
    const player = createAudioPlayer(SOURCES[name], {
      downloadFirst: true,
      updateInterval: 100,
    });
    player.volume = volume;
    let removed = false;
    let started = false;
    const cleanup = () => {
      if (removed) return;
      removed = true;
      try {
        player.remove();
      } catch (e) {
        console.warn('[sound] player remove fail', name, e);
      }
    };
    const start = () => {
      if (started || removed) return;
      started = true;
      player.volume = volume;
      player.play();
    };
    try {
      player.addListener('playbackStatusUpdate', (status) => {
        if (status.error) {
          console.warn('[sound] playback error', name, status.error);
          cleanup();
          return;
        }
        if (status.isLoaded) start();
        if (status.didJustFinish) cleanup();
      });
    } catch (e) {
      console.warn('[sound] status listener fail', name, e);
      start();
    }
    // Safety: isLoaded event miss ho jaye to bhi ek baar try ho,
    // aur didJustFinish na aaye to player atka na rahe.
    setTimeout(start, 1500);
    setTimeout(cleanup, 6000);
  } catch (e) {
    // Sound fail ho to UI kabhi na ruke, par chupke se niglo mat.
    console.warn('[sound] play fail', name, e);
  }
}
