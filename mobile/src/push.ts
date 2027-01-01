// M7 Step 5 — push notifications (Expo).
//
// Asal sach (Expo official docs, SDK 53+): Android Expo Go me
// remote push NAHI chalta, development build / APK chahiye.
// Isliye yahan har kadam try/catch me hai: Expo Go me token nahi
// milega to chup-chaap skip, app crash kabhi nahi hoga. Dev
// build/APK me wahi code asal token dega aur backend me register
// karega.
//
// Audit3 hissa D: projectId na ho to pehle bhi 'unsupported' hi
// milta tha — owner/team ko pata hi nahi chalta tha ki setup
// baki hai ya Expo Go hai. Ab alag 'not-configured' status +
// pushConfigMessage() saaf wajah deta hai. Asal EAS projectId
// aur google-services.json bahar ke account ka kaam hai.
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import { api } from './api/client';

// Foreground me system banner nahi — app khud web jaisa toast +
// sound dikhayega (App.tsx listener). Badge system wala rakho.
Notifications.setNotificationHandler({
  handleNotification: async (notification) => {
    // Poll se bani local notification (Expo Go me asal push nahi
    // aata) foreground me bhi banner dikhayegi; awaaz app khud
    // bajata hai, isliye system sound band — dohra nahi bajega.
    const local =
      (notification.request.content.data as { local?: boolean } | null)
        ?.local === true;
    return {
      shouldShowBanner: local,
      shouldShowList: local,
      shouldPlaySound: false,
      shouldSetBadge: true,
    };
  },
});

export type PushStatus =
  | 'registered'
  | 'denied'
  | 'not-configured' // EAS projectId / google-services setup baki
  | 'unsupported' // Expo Go / emulator
  | 'error';

async function ensureAndroidChannel(): Promise<void> {
  if (Platform.OS !== 'android') return;
  // Android 13+ par permission prompt channel bane bina nahi aata,
  // isliye channel hamesha permission se pehle.
  await Notifications.setNotificationChannelAsync('default', {
    name: 'default',
    importance: Notifications.AndroidImportance.MAX,
    vibrationPattern: [0, 250, 250, 250],
    lightColor: '#1D7FE0',
    sound: 'default',
  });
}

function easProjectId(): string | undefined {
  const fromExtra = (
    Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined
  )?.eas?.projectId;
  const id = fromExtra ?? Constants.easConfig?.projectId ?? undefined;
  return id && id.trim() ? id.trim() : undefined;
}

/** Setup baki ho to saaf message, taiyaar ho to null. Settings
 * screen yahi dikhaye — jhootha "push on hai" kabhi nahi. */
export function pushConfigMessage(): string | null {
  if (!Device.isDevice) {
    return 'Push asal phone par hi chalega, emulator par nahi.';
  }
  if (!easProjectId()) {
    return (
      'Push setup abhi baki hai (EAS projectId nahi mila). ' +
      'App chalegi, par band app par notification nahi aayegi.'
    );
  }
  return null;
}

// 2027-01-01 live bug: getExpoPushTokenAsync token listener ko
// phir trigger karta hai, aur listener registerPushToken bulata
// tha — loop me app 1 second me ~10 baar push-token POST bhej
// raha tha, server 429 de raha tha aur Help Bot bhi block ho
// gaya tha. Isliye: ek samay par ek hi register, safal register
// ke 60 second ke andar dobara nahi (listener wala loop yahin
// rukega), aur fail hone par bhi 60 second tak dobara koshish
// nahi. Asal token roll iske baad aaye to register ho jayega;
// logout par ye haalat saaf ho jati hai.
// Team login par push register kabhi nahi — owner ki
// notification team ke phone par na jaye. App role dekh kar
// ye gate band karta hai; token roll listener bhi yahi rukega.
let pushAllowed = true;
export function setPushAllowed(allowed: boolean): void {
  pushAllowed = allowed;
  if (!allowed) {
    lastRegisteredToken = null;
    lastRegisterStatus = null;
    lastRegisterAt = 0;
  }
}
let registerInFlight: Promise<PushStatus> | null = null;
let lastRegisteredToken: string | null = null;
let lastRegisterAt = 0;
let lastRegisterStatus: PushStatus | null = null;
const REGISTER_GUARD_MS = 60_000;

async function doRegisterPushToken(): Promise<PushStatus> {
  try {
    if (!Device.isDevice) return 'unsupported';
    const projectId = easProjectId();
    if (!projectId) return 'not-configured';
    await ensureAndroidChannel();
    const existing = await Notifications.getPermissionsAsync();
    let status = existing.status;
    if (status !== 'granted') {
      const asked = await Notifications.requestPermissionsAsync();
      status = asked.status;
    }
    if (status !== 'granted') return 'denied';
    const token = (
      await Notifications.getExpoPushTokenAsync({ projectId })
    ).data;
    if (token === lastRegisteredToken) return 'registered';
    await api.pushTokenRegister(token, Platform.OS);
    lastRegisteredToken = token;
    return 'registered';
  } catch {
    // Expo Go (Android SDK 53+) yahin aayega — saaf skip.
    return 'unsupported';
  }
}

/**
 * Login ke baad bulao. Permission zabardasti nahi: pehle se mili
 * ho to seedha token, na mili ho to ek baar system prompt.
 * Token backend ko bhejna fail ho to bhi app chalta rahega.
 */
export function registerPushToken(): Promise<PushStatus> {
  if (!pushAllowed) return Promise.resolve('unsupported');
  if (registerInFlight) return registerInFlight;
  if (
    lastRegisterStatus &&
    Date.now() - lastRegisterAt < REGISTER_GUARD_MS
  ) {
    return Promise.resolve(lastRegisterStatus);
  }
  registerInFlight = doRegisterPushToken()
    .then((status) => {
      lastRegisterStatus = status;
      lastRegisterAt = Date.now();
      return status;
    })
    .finally(() => {
      registerInFlight = null;
    });
  return registerInFlight;
}

/** Logout se pehle: backend se token saaf (best-effort). */
export async function unregisterPushToken(): Promise<void> {
  lastRegisteredToken = null;
  lastRegisterStatus = null;
  lastRegisterAt = 0;
  try {
    await api.pushTokenUnregister();
  } catch {
    // Backend logout bhi token saaf karta hai, isliye fail chalega.
  }
}

/** Token badal jaye (roll) to naya backend me register karo. */
export function watchPushTokenRoll(): { remove: () => void } {
  try {
    const sub = Notifications.addPushTokenListener(() => {
      void registerPushToken();
    });
    return sub;
  } catch {
    return { remove: () => undefined };
  }
}

export interface PushTapData {
  type?: string;
  link?: string;
}

/** Notification tap (app band/background se khule tab bhi). */
export function watchNotificationTap(
  onTap: (data: PushTapData) => void,
): { remove: () => void } {
  try {
    const sub = Notifications.addNotificationResponseReceivedListener(
      (response) => {
        const data = response.notification.request.content
          .data as PushTapData;
        onTap(data ?? {});
      },
    );
    return sub;
  } catch {
    return { remove: () => undefined };
  }
}

/** App foreground me ho aur push aaye — toast/sound ke liye. */
export function watchNotificationReceived(
  onReceived: (title: string, data: PushTapData) => void,
): { remove: () => void } {
  try {
    const sub = Notifications.addNotificationReceivedListener(
      (notification) => {
        const content = notification.request.content;
        onReceived(
          content.title ?? '',
          (content.data as PushTapData) ?? {},
        );
      },
    );
    return sub;
  } catch {
    return { remove: () => undefined };
  }
}

/** App band haalat me tap karke khula ho to pehla tap pakdo. */
export async function initialNotificationTap(): Promise<PushTapData | null> {
  try {
    const response =
      await Notifications.getLastNotificationResponseAsync();
    if (!response) return null;
    return (response.notification.request.content.data as PushTapData) ?? {};
  } catch {
    return null;
  }
}

/** Phone ke app-icon badge par unread count. */
export async function setAppBadge(count: number): Promise<void> {
  try {
    await Notifications.setBadgeCountAsync(Math.max(0, count));
  } catch {
    // Expo Go / unsupported — badge bas nahi lagega.
  }
}

/**
 * Poll me nayi notification dikhte hi turant local notification.
 * Expo Go (Android) me remote push nahi aata, par local
 * notification chalta hai — isliye booking ka banner bina
 * Firebase setup ke bhi turant aayega. Permission ek baar
 * maangi jayegi; mana ho to chup-chaap skip (toast+sound
 * app ke andar phir bhi chalega). Dedupe caller ke seen-id
 * set se hota hai — ek id par ek hi baar bulao.
 */
export async function showLocalNotification(
  title: string,
  body: string,
  data: PushTapData & { notifId?: number },
): Promise<void> {
  try {
    if (!Device.isDevice || !title) return;
    await ensureAndroidChannel();
    const existing = await Notifications.getPermissionsAsync();
    let status = existing.status;
    if (status !== 'granted' && existing.canAskAgain) {
      status = (await Notifications.requestPermissionsAsync()).status;
    }
    if (status !== 'granted') return;
    await Notifications.scheduleNotificationAsync({
      identifier:
        data.notifId != null ? `local-notif-${data.notifId}` : undefined,
      content: {
        title,
        body: body || undefined,
        data: { ...data, local: true },
        sound: false,
      },
      trigger: null,
    });
  } catch {
    // Expo Go / permission / channel — banner na aaye to bhi
    // app ka toast+sound chalega, crash kabhi nahi.
  }
}
