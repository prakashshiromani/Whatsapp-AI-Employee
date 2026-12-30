// Help Bot (Step 7) — owner app ke andar type/voice/photo se bole,
// bot draft card dikhaye, Haan par hi change lage, galti par Undo.
// Sawaal ka jawab Q&A list / backend se hi aata hai, andaza nahi.
// Photo par jhootha "photo padh lunga" claim nahi hai — caption me
// details likhne ki honest line dikhti hai, backend jo bole wahi
// chat me aata hai. Chat server par save hoti hai (history) —
// app band karke kholo, purani baat wapas; History se purani
// chat kholkar aage baat, delete bhi. Token kabhi log/cache
// nahi hota, logout par screen ki copy saaf ho jati hai.
// Audit fix-all (29 Dec): generation-token (C3), warnings patti
// (C4), draft expiry + ek-tap naya draft (H11), mount par server
// state se pending draft/Undo wapas (H12), 401 par chat saaf +
// login raasta (H14), idempotency key (H15), busy me typing +
// 30s der-sandesh + cancel (H16).
import { Ionicons } from '@expo/vector-icons';
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
} from 'expo-audio';
import * as DocumentPicker from 'expo-document-picker';
import * as ImagePicker from 'expo-image-picker';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ElementRef,
} from 'react';
import {
  ActivityIndicator,
  Animated,
  Image,
  Keyboard,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import {
  api,
  ApiError,
  type HelpBotChat,
  type HelpBotDraft,
  type HelpBotHistoryMessage,
  type HelpBotQaItem,
  type HelpBotReply,
} from '../../api/client';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import { VoiceRetryBar } from '../../components/VoiceRetryBar';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { HelpBotLogo } from '../../components/HelpBotLogo';
import { useQueryClient } from '@tanstack/react-query';

import { useToast } from '../../components/Toast';
import {
  bumpHelpBotGeneration,
  getHelpBotGeneration,
  loadHelpBotChat,
  notifyHelpBotSessionExpired,
  registerHelpBotClear,
  saveHelpBotChat,
} from '../../helpBotState';
import { friendlyError, useI18n } from '../../i18n';
import { useKeyboardPad } from '../../keyboardPad';
import { playSound } from '../../sound';
import { colors, fonts, radius, shadow, touch, type } from '../../theme';

type DraftState =
  | 'pending'
  | 'confirming'
  | 'confirmed'
  | 'rejecting'
  | 'rejected'
  | 'expired'
  | 'undoing'
  | 'undone';

// Server draft payload (contract 29 Dec): warnings[] + expires_at
// har draft ke saath aate hain; hours/closed_days card rows bhi.
interface DraftHourRow {
  day?: string;
  label?: string;
  old?: string | null;
  new?: string | null;
  closed?: boolean;
  becoming_closed?: boolean;
}
type DraftExt = HelpBotDraft & {
  warnings?: string[];
  expires_at?: string | null;
  hours?: DraftHourRow[];
  closed_days?: DraftHourRow[];
};

interface ChatMsg {
  id: number;
  role: 'owner' | 'bot';
  text: string;
  kind?: 'welcome';
  photoUri?: string;
  draft?: DraftExt;
  draftState?: DraftState;
  changeId?: number | string;
  canUndo?: boolean;
  // Draft expire ho jaye to ek-tap naya draft isi asal baat se
  // banta hai (H11) — owner ko dobara type nahi karna padta.
  sourceText?: string;
  sourcePhoto?: PendingPhoto & { caption: string };
}

interface PendingPhoto {
  uri: string;
  name: string;
  mimeType: string;
  kind: 'photo' | 'pdf';
  size?: number;
}

// Screen band karke wapas kholo to baat wahi se chale — sirf
// memory me, app band hote hi saaf. Saved copy helpBotState me
// rehti hai taaki logout par screen band ho tab bhi purani chat
// saaf ho jaye (C3). Draft ki haalat bhi yahi rehti hai taaki
// confirm hua draft dobara pending na dikhe.
let nextId = 1;
const newId = () => nextId++;
const welcomeMsg = (): ChatMsg => ({
  id: newId(),
  role: 'bot',
  text: '',
  kind: 'welcome',
});

// Har koshish ki apni idempotency key (H15); retry par wahi key
// dobara jati hai taaki jawab raste me khoya ho to server dusra
// draft/change na banaye.
let keySeq = 0;
const newIdempotencyKey = (): string =>
  `hb-${Date.now().toString(36)}-${(++keySeq).toString(36)}-${Math.random()
    .toString(36)
    .slice(2, 10)}`;

interface HelpBotCallOpts {
  idempotencyKey?: string;
  signal?: AbortSignal;
  chatId?: number | null;
}

interface HelpBotStateReply {
  pending_draft?: (DraftExt & { reply?: string }) | { draft?: DraftExt; reply?: string } | null;
  last_change?: {
    id?: number | string;
    change_id?: number | string;
    can_undo?: boolean;
    reply?: string;
    summary?: string;
    title?: string;
    draft?: DraftExt;
    chat_id?: number | null;
  } | null;
  chats?: HelpBotChat[];
  active_chat_id?: number | null;
  messages?: HelpBotHistoryMessage[];
}

// API contract (29 Dec): GET /api/mobile/v1/help-bot/state,
// POST /api/mobile/v1/help-bot/drafts/{id}/reject, aur har
// message/confirm/undo/reject par X-Idempotency-Key header.
// client.ts in opts ko header me badalta hai; yahan type alag se
// rakha hai taaki contract ek jagah saaf dikhe.
interface HelpBotApiExt {
  helpBotMessage: (
    text: string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotPhoto: (
    photo: PendingPhoto,
    caption: string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotPdf: (
    photo: PendingPhoto,
    caption: string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotDraftConfirm: (
    id: number | string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotDraftReject?: (
    id: number | string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotChangeUndo: (
    id: number | string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotState?: (
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotStateReply>;
  helpBotQa: (lang: string) => Promise<{ items?: HelpBotQaItem[] }>;
  helpBotChats: () => Promise<{ chats?: HelpBotChat[] }>;
  helpBotNewChat: (
    lang: string,
  ) => Promise<{ chat?: HelpBotChat; chat_id?: number }>;
  helpBotChat: (
    chatId: number,
    lang: string,
  ) => Promise<HelpBotStateReply>;
  helpBotDeleteChat: (
    chatId: number,
    lang: string,
  ) => Promise<{ deleted_chat_id?: number }>;
  helpBotQaSave: (
    q: string,
    a: string,
    lang: string,
    opts?: HelpBotCallOpts,
  ) => Promise<HelpBotReply>;
  helpBotTranscribe: (
    file: { uri: string; name: string; mimeType: string },
    lang: string,
  ) => Promise<{ text?: string }>;
}
const hbApi = api as unknown as HelpBotApiExt;

type ErrShape = ApiError & {
  code?: string;
  status?: number;
  statusCode?: number;
  retry_after_seconds?: number;
  retryAfterSeconds?: number;
};
const errCode = (e: unknown): string =>
  String((e as ErrShape | null)?.code ?? '');
const errStatus = (e: unknown): number =>
  Number((e as ErrShape | null)?.status ?? (e as ErrShape | null)?.statusCode ?? 0);
const isSessionExpired = (e: unknown): boolean =>
  errStatus(e) === 401 || errCode(e) === 'session_expired';
const isDraftExpired = (e: unknown): boolean =>
  errCode(e) === 'draft_expired' || errStatus(e) === 410;
const isNetworkErr = (e: unknown): boolean =>
  errCode(e) === 'network_error' ||
  errStatus(e) === 0 ||
  /network|failed to fetch/i.test(e instanceof Error ? e.message : '');

// Bot ke *shabd* / **shabd** bold — web Test Chat wala hi niyam,
// important shabd hamesha bold dikhte hain.
function BoldText({ text, style }: { text: string; style?: object }) {
  const parts = text.split(/\*\*(.+?)\*\*|\*(.+?)\*/g);
  return (
    <Text style={style}>
      {parts.map((part, i) => {
        if (part === undefined) return null;
        // split ke capture group: har teesra hissa bold wala hai.
        const bold = i % 3 !== 0;
        return bold ? (
          <Text key={i} style={styles.bold}>
            {part}
          </Text>
        ) : (
          <Text key={i}>{part}</Text>
        );
      })}
    </Text>
  );
}

function TypingDots() {
  const a = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(a, { toValue: 1, duration: 450, useNativeDriver: true }),
        Animated.timing(a, { toValue: 0, duration: 450, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [a]);
  return (
    <View style={styles.typingRow} accessibilityRole="text">
      {[0, 1, 2].map((i) => (
        <Animated.View
          key={i}
          style={[
            styles.typingDot,
            {
              opacity: a.interpolate({
                inputRange: [0, 1],
                outputRange: i === 1 ? [1, 0.35] : [0.35, 1],
              }),
              transform: [
                {
                  translateY: a.interpolate({
                    inputRange: [0, 1],
                    outputRange: i === 1 ? [-3, 0] : [0, -3],
                  }),
                },
              ],
            },
          ]}
        />
      ))}
    </View>
  );
}

export function HelpBotScreen() {
  const { lang, t } = useI18n();
  const { showToast } = useToast();
  const qc = useQueryClient();
  const [messages, setMessages] = useState<ChatMsg[]>(() => {
    const saved = loadHelpBotChat<ChatMsg>();
    return saved.length ? saved : [welcomeMsg()];
  });
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  // Busy kis kaam ka hai — typing bubble ka sandesh usi hisaab
  // se (confirm/undo par "Soch raha hoon" nahi).
  const [busyKind, setBusyKind] = useState<
    'message' | 'confirm' | 'undo' | 'reject' | null
  >(null);
  const [slow, setSlow] = useState(false);
  // Hara dot sachcha: online sirf tab jab server se jawab aaya
  // ho; busy par peela, network fail par laal, baaki error par
  // grey (audit medium).
  const [conn, setConn] = useState<
    'checking' | 'online' | 'busy' | 'offline' | 'error'
  >('checking');
  const [sessionExpired, setSessionExpired] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [photo, setPhoto] = useState<PendingPhoto | null>(null);
  const [photoSheet, setPhotoSheet] = useState(false);
  const [newChatOpen, setNewChatOpen] = useState(false);
  // Chat history (server): khuli chat ki id, purani chat list,
  // History panel aur delete-confirm wala target.
  const [chatId, setChatId] = useState<number | null>(null);
  const chatIdRef = useRef<number | null>(null);
  const [chats, setChats] = useState<HelpBotChat[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const [deleteTarget, setDeleteTarget] =
    useState<HelpBotChat | null>(null);
  const [qaOpen, setQaOpen] = useState(false);
  const [qaItems, setQaItems] = useState<HelpBotQaItem[] | null>(null);
  const [qaBusy, setQaBusy] = useState(false);
  const [qaError, setQaError] = useState('');
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  // Audit3-D voice retry: mic permission/transcribe fail par
  // "Dobara bolo + Mic settings" bar composer ke upar.
  const [micFailed, setMicFailed] = useState(false);
  const [recordSecs, setRecordSecs] = useState(0);
  // Waveform bars (Muse app jaisa mic, Prakash 28 Dec): bolne par
  // bars awaaz ke saath hilti hain. Expo Go me live speech-to-text
  // nahi chalta (native module, dev build lagega) — isliye recording
  // ke baad suna text typewriter se bar me aata hai, jhootha
  // "live likh raha hoon" claim screen par nahi hai.
  const [levels, setLevels] = useState<number[]>(() =>
    Array.from({ length: 28 }, () => 0.06),
  );
  const [failed, setFailed] = useState<{
    message: string;
    retry: () => void;
  } | null>(null);
  const scrollRef = useRef<{ scrollToEnd: (o?: { animated?: boolean }) => void } | null>(null);
  // Keyboard khule to typing bar uske upar rahe, chat bhi upar
  // sarke (30 Dec phone bug). Naap keyboardPad hook leta hai.
  const {
    rootRef: kbRootRef,
    pad: kbPad,
    onRootLayout: onKbRootLayout,
    keyboardOpen,
  } = useKeyboardPad();
  useEffect(() => {
    // Pad 0 ho tab bhi (tab bar keyboard ke upar, screen sikudi
    // hui) aakhri message neeche chhup sakta hai — keyboard
    // khulne par hi scroll karo, pad ke bharose nahi.
    if (!keyboardOpen) return;
    const t = setTimeout(
      () => scrollRef.current?.scrollToEnd({ animated: true }),
      60,
    );
    return () => clearTimeout(t);
  }, [keyboardOpen, kbPad]);
  const busyRef = useRef(false);
  // C3 generation-token: clear/new-chat/cancel par generation
  // badhta hai, purani generation ka jawab phenk diya jata hai.
  const genRef = useRef(getHelpBotGeneration());
  const opRef = useRef<{
    gen: number;
    controller: AbortController;
    retry: (() => void) | null;
    onCancel: (() => void) | null;
  } | null>(null);
  const slowTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Confirm/undo/reject ki idempotency key card ke saath bandhi
  // rehti hai — Haan dobara dabaye ya retry kare, wahi key jati
  // hai, dusra change nahi banta (H15).
  const actionKeys = useRef(new Map<string, string>());
  const qaQueue = useRef<HelpBotQaItem[]>([]);
  const sessionNotified = useRef(false);
  const recordTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const meterTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const typeTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const recordStartedAt = useRef(0);
  const lastLoudAt = useRef(0);
  const heardSpeech = useRef(false);
  const recordingRef = useRef(false);
  const inputRef = useRef<ElementRef<typeof TextInput> | null>(null);
  const recorder = useAudioRecorder({
    ...RecordingPresets.HIGH_QUALITY,
    // Dictation ke liye halki recording: mono 16kHz 32kbps —
    // upload aur STT dono tez. HIGH_QUALITY stereo bhaari tha,
    // slow net par spinner der tak ghumta tha.
    sampleRate: 16000,
    numberOfChannels: 1,
    bitRate: 32000,
    isMeteringEnabled: true,
  });

  // Chat poori saaf + chalta kaam radd. Generation pehle hi
  // badh chuka hota hai (clearHelpBotChat) ya yahan badhta hai,
  // isliye der se aaya purana jawab kabhi nahi judta (C3).
  const resetChat = useCallback((seedWelcome: boolean) => {
    genRef.current = getHelpBotGeneration();
    opRef.current?.controller.abort();
    opRef.current = null;
    if (slowTimer.current) clearTimeout(slowTimer.current);
    if (typeTimer.current) clearInterval(typeTimer.current);
    // Recording beech me ho to wo bhi band — purani awaaz naye
    // session ke bar me kabhi na aaye.
    if (recordTimer.current) clearInterval(recordTimer.current);
    if (meterTimer.current) clearInterval(meterTimer.current);
    recordingRef.current = false;
    setRecording(false);
    setTranscribing(false);
    if (recorder.isRecording) void recorder.stop().catch(() => undefined);
    busyRef.current = false;
    setBusy(false);
    setBusyKind(null);
    setSlow(false);
    setMessages(seedWelcome ? [welcomeMsg()] : []);
    saveHelpBotChat([]);
    setFailed(null);
    setPhoto(null);
    setPhotoSheet(false);
    setInput('');
    setQaItems(null);
    setQaOpen(false);
    chatIdRef.current = null;
    setChatId(null);
    setChats([]);
    setHistoryOpen(false);
    setDeleteTarget(null);
    qaQueue.current = [];
    actionKeys.current.clear();
    setQaBusy(false);
  }, [recorder]);

  // H14: 401 / session_expired — chat saaf, retry band, login
  // ka raasta. Handler session layer ne register kiya ho to
  // seedha login screen; na ho to bar me button + hint.
  const handleSessionExpired = useCallback(() => {
    bumpHelpBotGeneration();
    resetChat(false);
    setSessionExpired(true);
    setConn('error');
    if (!sessionNotified.current) {
      sessionNotified.current = true;
      notifyHelpBotSessionExpired();
    }
    // Handler ne beech me clear bulaya ho to bhi login bar
    // dikhta rahe; asal login par clear use band kar dega.
    setSessionExpired(true);
  }, [resetChat]);

  // H12: mount par server state — pending draft aur pichhla
  // change (Undo) wapas. Jo card chat me pehle se hai wo dobara
  // nahi judta (draft/change id se dedupe).
  const applyHistory = useCallback(
    (res: HelpBotStateReply): boolean => {
      if (!Array.isArray(res.messages) &&
          res.active_chat_id === undefined) {
        return false;
      }
      if (Array.isArray(res.chats)) setChats(res.chats);
      const active = res.active_chat_id ?? null;
      chatIdRef.current = active;
      setChatId(active);
      const rows = Array.isArray(res.messages) ? res.messages : [];
      if (!rows.length) {
        setMessages([welcomeMsg()]);
        return true;
      }
      let lastOwner = '';
      const mapped: ChatMsg[] = rows.map((m) => {
        if (m.role === 'owner') {
          lastOwner = m.source_text || m.text || '';
          return { id: newId(), role: 'owner' as const, text: m.text };
        }
        const draft = (m.draft ?? m.payload?.draft ?? undefined) as
          | DraftExt
          | undefined;
        const status = m.draft_status ?? m.payload?.draft_status;
        const draftState: DraftState | undefined = !draft
          ? undefined
          : status === 'applied'
            ? 'confirmed'
            : status === 'discarded'
              ? 'rejected'
              : status === 'expired'
                ? 'expired'
                : 'pending';
        const changeId = m.change_id ?? m.payload?.change_id;
        return {
          id: newId(),
          role: 'bot' as const,
          text: m.text || m.payload?.reply || '',
          draft,
          draftState,
          changeId: changeId ?? undefined,
          canUndo:
            m.can_undo ?? m.payload?.can_undo ??
            (changeId ? m.change_status === 'applied' : undefined),
          sourceText: lastOwner || undefined,
        };
      });
      setMessages(mapped);
      return true;
    },
    [],
  );

  const refreshChats = useCallback(async () => {
    try {
      const res = await hbApi.helpBotChats();
      if (Array.isArray(res.chats)) {
        setChats(res.chats);
        setHistoryError(false);
      } else {
        setHistoryError(true);
      }
    } catch {
      // Chup-chaap khali mat dikhao — panel me wajah + retry.
      setHistoryError(true);
    }
  }, []);

  const noteChat = useCallback(
    (res: HelpBotReply | null | undefined) => {
      if (res?.chat_id) {
        chatIdRef.current = res.chat_id;
        setChatId(res.chat_id);
        void refreshChats();
      }
    },
    [refreshChats],
  );

  const loadState = useCallback(
    async (silent401: boolean, replaceHistory = false) => {
      const gen = genRef.current;
      if (!hbApi.helpBotState) {
        // client.ts me state wala raasta na ho to dot jhootha
        // hara na dikhayein — checking se online tabhi jab
        // koi asal jawab aaye; yahan purana vyavhaar rakha hai
        // taaki screen atki na lage (notes me wiring pending).
        setConn((c) => (c === 'checking' ? 'online' : c));
        return;
      }
      try {
        const res = await hbApi.helpBotState(lang);
        if (gen !== genRef.current) return;
        sessionNotified.current = false;
        setConn('online');
        // History: mount/reopen par server wali baat hi sach hai
        // — purani chat wapas, draft/Undo apni jagah. Beech ke
        // refresh (cancel ke baad) par screen ki baat nahi
        // badalti, sirf list/chat-id taaza hota hai.
        if (replaceHistory && applyHistory(res)) return;
        if (Array.isArray(res.chats)) setChats(res.chats);
        if (chatIdRef.current === null &&
            res.active_chat_id != null) {
          chatIdRef.current = res.active_chat_id;
          setChatId(res.active_chat_id);
        }
        const restored: ChatMsg[] = [];
        const lc = res.last_change;
        const changeId = lc?.change_id ?? lc?.id;
        if (lc && changeId !== undefined && lc.can_undo !== false) {
          restored.push({
            id: newId(),
            role: 'bot',
            text:
              (lc.reply ?? lc.summary ?? lc.title ?? '').trim() ||
              t('help.restored_change'),
            draft: lc.draft,
            draftState: 'confirmed',
            changeId,
            canUndo: true,
          });
        }
        const pd = res.pending_draft;
        const draft: DraftExt | undefined = pd
          ? ((pd as { draft?: DraftExt }).draft ?? (pd as DraftExt))
          : undefined;
        if (draft && draft.id !== undefined) {
          restored.push({
            id: newId(),
            role: 'bot',
            text:
              ((pd as { reply?: string })?.reply ?? '').trim() ||
              t('help.restored_draft'),
            draft,
            draftState: 'pending',
          });
        }
        if (!restored.length) return;
        setMessages((list) => {
          const fresh = restored.filter((r) => {
            if (r.draft && r.draftState === 'pending') {
              return !list.some((m) => m.draft?.id === r.draft?.id);
            }
            if (r.changeId !== undefined) {
              return !list.some((m) => m.changeId === r.changeId);
            }
            return true;
          });
          return fresh.length ? [...list, ...fresh] : list;
        });
      } catch (e) {
        if (gen !== genRef.current) return;
        if (isSessionExpired(e)) {
          // Logout ke baad clear par bulaya gaya ho to 401
          // apekshit hai — bar/notify nahi, chat saaf hi rahegi.
          if (!silent401) handleSessionExpired();
          return;
        }
        setConn(isNetworkErr(e) ? 'offline' : 'error');
      }
    },
    [applyHistory, handleSessionExpired, lang, t],
  );

  // Logout / dusra business login (audit Critical 2 + C3):
  // session yahan se chat saaf karta hai. Generation
  // clearHelpBotChat pehle badha chuka hota hai; chalta request
  // abort bhi hota hai aur uska jawab phenk diya jata hai.
  // Saaf hone ke baad naye business ka pending draft/Undo
  // server se wapas aata hai (logout ho to 401 chup-chaap).
  useEffect(() => {
    registerHelpBotClear(() => {
      sessionNotified.current = false;
      setSessionExpired(false);
      resetChat(true);
      void loadState(true, true);
    });
    return () => registerHelpBotClear(null);
  }, [loadState, resetChat]);

  // Mount par ek baar state (H12).
  const mountedGen = useRef<number | null>(null);
  useEffect(() => {
    if (mountedGen.current === genRef.current) return;
    mountedGen.current = genRef.current;
    void loadState(false, true);
    // Sirf mount par — lang badalne par draft dobara nahi aata.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Draft expiry samay par card khud band ho jaye (H11) —
  // har 30 second me ghadi taaza.
  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 30000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    saveHelpBotChat(messages);
    const id = setTimeout(
      () => scrollRef.current?.scrollToEnd({ animated: true }),
      60,
    );
    return () => clearTimeout(id);
  }, [messages, busy, qaOpen]);

  // Screen band ho to recording atki na rahe.
  useEffect(
    () => () => {
      if (recordTimer.current) clearInterval(recordTimer.current);
      if (meterTimer.current) clearInterval(meterTimer.current);
      if (typeTimer.current) clearInterval(typeTimer.current);
      if (recorder.isRecording) void recorder.stop().catch(() => undefined);
    },
    [recorder],
  );

  const errText = useCallback(
    (e: unknown): string => {
      if (isSessionExpired(e)) return t('help.session_expired');
      if (isDraftExpired(e)) return t('help.draft_expired');
      const base = friendlyError(e, t, lang);
      // Rate-limit par "kitni der" server bataye to dikhao.
      const wait = Number(
        (e as ErrShape | null)?.retry_after_seconds ??
          (e as ErrShape | null)?.retryAfterSeconds ??
          0,
      );
      if (errCode(e) === 'rate_limited' && wait > 0) {
        return `${base} ${t('help.rate_wait', { sec: String(Math.ceil(wait)) })}`;
      }
      return base;
    },
    [lang, t],
  );

  const patchMsg = useCallback((id: number, patch: Partial<ChatMsg>) => {
    setMessages((list) =>
      list.map((m) => (m.id === id ? { ...m, ...patch } : m)),
    );
  }, []);

  const addBotReply = useCallback(
    (
      res: HelpBotReply,
      source?: { sourceText?: string; sourcePhoto?: PendingPhoto & { caption: string } },
    ) => {
      noteChat(res);
      const reply = (res.reply ?? '').trim();
      const draft = (res.draft ?? undefined) as DraftExt | undefined;
      // Khaali jawab par khaali avatar row nahi (audit medium).
      if (!reply && !draft) {
        showToast(t('help.empty_reply'), 'error');
        return;
      }
      setMessages((list) => {
        // Retry/cancel ke baad wahi draft dobara aaye to dusra
        // card nahi banta (H15 ka chat-side hissa).
        if (draft && list.some((m) => m.draft?.id === draft.id)) {
          return list;
        }
        return [
          ...list,
          {
            id: newId(),
            role: 'bot',
            text: reply,
            draft,
            draftState: draft ? 'pending' : undefined,
            sourceText: source?.sourceText,
            sourcePhoto: source?.sourcePhoto,
          },
        ];
      });
      if (draft) void playSound('approval');
    },
    [noteChat, showToast, t],
  );

  // Ek hi kaam ek samay par — double-tap par dusra request nahi.
  // Har kaam generation pakadta hai (C3): beech me clear/cancel
  // ho jaye to der se aaya jawab/jhootha error phenk diya jata
  // hai. 30 second se zyada lage to der-wala sandesh + cancel
  // dikhta hai (H16). onFail true lautaye to toast nahi aata
  // (jaise draft expire par card khud bolta hai).
  const runBusy = useCallback(
    async (
      kind: 'message' | 'confirm' | 'undo' | 'reject',
      work: (signal: AbortSignal) => Promise<void>,
      onFail: (msg: string, e: unknown) => boolean | void,
      retry: (() => void) | null,
      onCancel?: () => void,
    ) => {
      if (busyRef.current) return;
      const gen = genRef.current;
      const controller = new AbortController();
      opRef.current = { gen, controller, retry, onCancel: onCancel ?? null };
      busyRef.current = true;
      setBusy(true);
      setBusyKind(kind);
      setSlow(false);
      setFailed(null);
      setConn('busy');
      if (slowTimer.current) clearTimeout(slowTimer.current);
      slowTimer.current = setTimeout(() => {
        if (gen === genRef.current) setSlow(true);
      }, 30000);
      try {
        await work(controller.signal);
        if (gen !== genRef.current) return;
        sessionNotified.current = false;
        setConn('online');
      } catch (e) {
        if (gen !== genRef.current) return;
        if (isSessionExpired(e)) {
          handleSessionExpired();
          return;
        }
        setConn(isNetworkErr(e) ? 'offline' : 'error');
        const msg = errText(e);
        const handled = onFail(msg, e);
        if (!handled) showToast(msg, 'error');
      } finally {
        if (opRef.current?.gen === gen) {
          opRef.current = null;
          busyRef.current = false;
          setBusy(false);
          setBusyKind(null);
          setSlow(false);
          if (slowTimer.current) clearTimeout(slowTimer.current);
          // Busy ke beech aaye Q&A jawab ab kram se judte hain.
          if (qaQueue.current.length && gen === genRef.current) {
            const queued = qaQueue.current;
            qaQueue.current = [];
            setMessages((list) => [
              ...list,
              ...queued.flatMap((item) => [
                { id: newId(), role: 'owner' as const, text: item.q },
                { id: newId(), role: 'bot' as const, text: item.a },
              ]),
            ]);
            for (const item of queued) {
              void hbApi
                .helpBotQaSave(item.q, item.a, lang, {
                  chatId: chatIdRef.current,
                })
                .then((r) => noteChat(r))
                .catch(() => undefined);
            }
          }
        }
      }
    },
    [errText, handleSessionExpired, lang, noteChat, showToast],
  );

  // Chalta kaam radd (H16): generation badha do taaki server se
  // der se aaya jawab chat me na jude; retry wahi idempotency
  // key se jayega, isliye server par duplicate nahi banega.
  const cancelBusy = useCallback(() => {
    const op = opRef.current;
    if (!op) return;
    bumpHelpBotGeneration();
    genRef.current = getHelpBotGeneration();
    op.controller.abort();
    opRef.current = null;
    busyRef.current = false;
    setBusy(false);
    setBusyKind(null);
    setSlow(false);
    if (slowTimer.current) clearTimeout(slowTimer.current);
    op.onCancel?.();
    if (qaQueue.current.length) {
      const queued = qaQueue.current;
      qaQueue.current = [];
      setMessages((list) => [
        ...list,
        ...queued.flatMap((item) => [
          { id: newId(), role: 'owner' as const, text: item.q },
          { id: newId(), role: 'bot' as const, text: item.a },
        ]),
      ]);
      for (const item of queued) {
        void hbApi
          .helpBotQaSave(item.q, item.a, lang, {
            chatId: chatIdRef.current,
          })
          .then((r) => noteChat(r))
          .catch(() => undefined);
      }
    }
    if (op.retry) {
      setFailed({ message: t('help.cancelled'), retry: op.retry });
    }
    // Radd kiya kaam server tak pahunch gaya ho to pending
    // draft/Undo state se wapas dikh jayega, dot bhi sachcha
    // ho jayega.
    setConn('checking');
    void loadState(true);
  }, [lang, loadState, noteChat, t]);

  // Owner ka message chat me sirf ek baar judta hai; retry par
  // sirf request dobara jata hai, wahi idempotency key ke saath
  // — dusri retry par bhi message do baar nahi, draft do baar
  // nahi (audit medium + H15).
  const sendText = useCallback(
    (raw: string, fromComposer = false) => {
      const text = raw.trim();
      if (!text || busyRef.current || sessionExpired) return;
      const key = newIdempotencyKey();
      setMessages((list) => [...list, { id: newId(), role: 'owner', text }]);
      if (fromComposer) setInput('');
      const attempt = () =>
        runBusy(
          'message',
          async (signal) =>
            addBotReply(
              await hbApi.helpBotMessage(text, lang, {
                idempotencyKey: key,
                signal,
                chatId: chatIdRef.current,
              }),
              { sourceText: text },
            ),
          (msg) => setFailed({ message: msg, retry: () => void attempt() }),
          () => void attempt(),
        );
      void attempt();
    },
    [addBotReply, lang, runBusy, sessionExpired],
  );

  const sendPhoto = useCallback(
    (sendingArg?: PendingPhoto & { caption: string }) => {
      const sending = sendingArg ?? photo;
      if (!sending || busyRef.current || sessionExpired) return;
      const caption = sendingArg ? sendingArg.caption : input.trim();
      const key = newIdempotencyKey();
      setMessages((list) => [
        ...list,
        {
          id: newId(),
          role: 'owner',
          text:
            caption ||
            (sending.kind === 'pdf'
              ? `${t('help.pdf_msg')}: ${sending.name}`
              : t('help.photo_msg')),
          photoUri: sending.kind === 'photo' ? sending.uri : undefined,
        },
      ]);
      if (!sendingArg) {
        setPhoto(null);
        setInput('');
      }
      const attempt = () =>
        runBusy(
          'message',
          async (signal) =>
            addBotReply(
              sending.kind === 'pdf'
                ? await hbApi.helpBotPdf(sending, caption, lang, {
                    idempotencyKey: key,
                    signal,
                    chatId: chatIdRef.current,
                  })
                : await hbApi.helpBotPhoto(sending, caption, lang, {
                    idempotencyKey: key,
                    signal,
                    chatId: chatIdRef.current,
                  }),
              { sourcePhoto: { ...sending, caption } },
            ),
          (msg) => setFailed({ message: msg, retry: () => void attempt() }),
          () => void attempt(),
        );
      void attempt();
    },
    [addBotReply, input, lang, photo, runBusy, sessionExpired, t],
  );

  const onSend = () => {
    if (photo) sendPhoto();
    else sendText(input, true);
  };

  const pickPhoto = useCallback(
    async (fromCamera: boolean) => {
      try {
        const perm = fromCamera
          ? await ImagePicker.requestCameraPermissionsAsync()
          : await ImagePicker.requestMediaLibraryPermissionsAsync();
        if (!perm.granted) {
          showToast(t('help.photo_permission'), 'error');
          return;
        }
        const picked = fromCamera
          ? await ImagePicker.launchCameraAsync({
              mediaTypes: ['images'],
              quality: 0.85,
            })
          : await ImagePicker.launchImageLibraryAsync({
              mediaTypes: ['images'],
              quality: 0.85,
              selectionLimit: 1,
            });
        if (picked.canceled || !picked.assets?.length) return;
        const asset = picked.assets[0];
        const mime = asset.mimeType ?? 'image/jpeg';
        if (!['image/jpeg', 'image/png', 'image/webp'].includes(mime)) {
          showToast(t('audit.file_bad_type'), 'error');
          return;
        }
        // Server photo cap 5 MB hai — preview dikhakar send par
        // reject karne se achha yahin saaf mana karo.
        if (typeof asset.fileSize === 'number' && asset.fileSize > 5 * 1024 * 1024) {
          showToast(t('audit.file_too_big', { mb: '5' }), 'error');
          return;
        }
        const ext =
          mime === 'image/png' ? 'png' : mime === 'image/webp' ? 'webp' : 'jpg';
        setPhoto({
          uri: asset.uri,
          name: asset.fileName ?? `help-photo.${ext}`,
          mimeType: mime,
          kind: 'photo',
          size: asset.fileSize,
        });
      } catch (e) {
        showToast(errText(e), 'error');
      }
    },
    [errText, showToast, t],
  );

  // Photo source: bada safed Alert popup nahi (Prakash 28 Dec —
  // "not look like a professional, zarurat hi nahi thi"). Neeche
  // se slide-up bottom sheet, do bade rows, koi lamba paragraph
  // nahi. Honest caption line photo preview me chhoti si hai.
  const askPhotoSource = () => {
    Keyboard.dismiss();
    setPhotoSheet(true);
  };

  const choosePhotoSource = (fromCamera: boolean) => {
    setPhotoSheet(false);
    // Sheet band hone ke baad picker kholo — Android par dono
    // ek saath khulne se picker atak sakta hai.
    setTimeout(() => void pickPhoto(fromCamera), 260);
  };

  // PDF attachment (Muse jaisa, Prakash 28 Dec): price list /
  // setup wali PDF, server text padhkar draft banata hai.
  const pickPdf = useCallback(async () => {
    try {
      const picked = await DocumentPicker.getDocumentAsync({
        type: 'application/pdf',
        copyToCacheDirectory: true,
        multiple: false,
      });
      if (picked.canceled || !picked.assets?.length) return;
      const asset = picked.assets[0];
      const isPdf =
        asset.mimeType === 'application/pdf' ||
        (asset.name ?? '').toLowerCase().endsWith('.pdf');
      if (!isPdf) {
        showToast(t('audit.file_bad_type'), 'error');
        return;
      }
      if (typeof asset.size === 'number' && asset.size > 10 * 1024 * 1024) {
        showToast(t('audit.file_too_big', { mb: '10' }), 'error');
        return;
      }
      setPhoto({
        uri: asset.uri,
        name: asset.name || 'document.pdf',
        mimeType: 'application/pdf',
        kind: 'pdf',
        size: asset.size,
      });
    } catch (e) {
      showToast(errText(e), 'error');
    }
  }, [errText, showToast, t]);

  const choosePdf = () => {
    setPhotoSheet(false);
    setTimeout(() => void pickPdf(), 260);
  };

  // Mic = dictation (Prakash 28 Dec): bolne par suna hua text
  // typing bar me aata hai, user padhkar theek karke khud send
  // dabata hai. Voice message seedha kabhi nahi jata.
  const stopAndTranscribe = useCallback(async () => {
    if (!recordingRef.current) return;
    recordingRef.current = false;
    if (recordTimer.current) clearInterval(recordTimer.current);
    if (meterTimer.current) clearInterval(meterTimer.current);
    setRecording(false);
    const secs = (Date.now() - recordStartedAt.current) / 1000;
    let uri: string | null = null;
    try {
      await recorder.stop();
      uri = recorder.uri;
    } catch (e) {
      setMicFailed(true);
      showToast(errText(e), 'error');
      return;
    }
    if (!uri || secs < 0.6) {
      showToast(t('help.mic_too_short'), 'error');
      return;
    }
    const ext = uri.split('.').pop()?.toLowerCase() || 'm4a';
    const file = {
      uri,
      name: `help-voice.${ext}`,
      mimeType: ext === 'wav' ? 'audio/wav' : ext === 'mp3' ? 'audio/mpeg' : 'audio/m4a',
    };
    setTranscribing(true);
    const gen = genRef.current;
    try {
      const res = await hbApi.helpBotTranscribe(file, lang);
      if (gen !== genRef.current) return;
      const heard = (res.text || '').trim();
      if (!heard) {
        showToast(t('help.mic_too_short'), 'error');
        return;
      }
      // Suna text shabd-shabd type hokar bar me aaye (Muse jaisa).
      // Pehle se text hai to aage jud jaye, purana na ude. User
      // beech me type kare to typewriter ruk jata hai.
      const words = heard.split(/\s+/).filter(Boolean);
      setInput((prev) => {
        const base = prev.trim() ? `${prev.trim()} ` : '';
        let i = 0;
        if (typeTimer.current) clearInterval(typeTimer.current);
        typeTimer.current = setInterval(() => {
          i += 1;
          setInput(base + words.slice(0, i).join(' '));
          if (i >= words.length && typeTimer.current) {
            clearInterval(typeTimer.current);
            typeTimer.current = null;
            inputRef.current?.focus();
          }
        }, 55);
        return base;
      });
    } catch (e) {
      if (gen !== genRef.current) return;
      if (isSessionExpired(e)) {
        handleSessionExpired();
        return;
      }
      setConn(isNetworkErr(e) ? 'offline' : 'error');
      setMicFailed(true);
      // Fail par asal wajah toast me, bar ka text jaisa tha waisa.
      showToast(errText(e), 'error');
    } finally {
      if (gen === genRef.current) setTranscribing(false);
    }
  }, [errText, handleSessionExpired, lang, recorder, showToast, t]);

  // Recording beech me radd — kuch send/transcribe nahi hota.
  const cancelRecording = useCallback(async () => {
    recordingRef.current = false;
    if (recordTimer.current) clearInterval(recordTimer.current);
    if (meterTimer.current) clearInterval(meterTimer.current);
    setRecording(false);
    try {
      await recorder.stop();
    } catch {
      // Radd karna hai, error dikhane ki zaroorat nahi.
    }
  }, [recorder]);

  const toggleMic = useCallback(async () => {
    if (recording) {
      void stopAndTranscribe();
      return;
    }
    if (sessionExpired) return;
    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) {
        setMicFailed(true);
        showToast(t('help.mic_permission'), 'error');
        return;
      }
      await setAudioModeAsync({
        allowsRecording: true,
        playsInSilentMode: true,
      });
      await recorder.prepareToRecordAsync();
      recorder.record();
      recordStartedAt.current = Date.now();
      lastLoudAt.current = Date.now();
      heardSpeech.current = false;
      recordingRef.current = true;
      setRecordSecs(0);
      setLevels(Array.from({ length: 28 }, () => 0.06));
      setMicFailed(false);
      setRecording(true);
      recordTimer.current = setInterval(
        () =>
          setRecordSecs(
            Math.floor((Date.now() - recordStartedAt.current) / 1000),
          ),
        500,
      );
      // Waveform + chup hone par khud rukna: awaaz aayi ho aur
      // phir 2.2 second chup rahe to recording band, text bar me.
      meterTimer.current = setInterval(() => {
        const db = recorder.getStatus().metering;
        const level =
          typeof db === 'number'
            ? Math.max(0.06, Math.min(1, Math.pow(10, db / 45)))
            : 0.06;
        setLevels((prev) => [...prev.slice(1), level]);
        if (Date.now() - recordStartedAt.current >= 60000) {
          // Max 60 second — recording atki na rahe (audit medium).
          void stopAndTranscribe();
        } else if (level > 0.32) {
          heardSpeech.current = true;
          lastLoudAt.current = Date.now();
        } else if (
          heardSpeech.current &&
          Date.now() - recordStartedAt.current > 2000 &&
          Date.now() - lastLoudAt.current > 2200
        ) {
          void stopAndTranscribe();
        }
      }, 90);
    } catch (e) {
      setMicFailed(true);
      showToast(errText(e), 'error');
    }
  }, [errText, recorder, recording, sessionExpired, showToast, stopAndTranscribe, t]);

  // App bhasha badle to purani bhasha ke Q&A na dikhen.
  useEffect(() => {
    setQaItems(null);
  }, [lang]);

  const loadQa = useCallback(async () => {
    if (qaBusy) return;
    const gen = genRef.current;
    setQaBusy(true);
    setQaError('');
    try {
      const res = await hbApi.helpBotQa(lang);
      if (gen !== genRef.current) return;
      setQaItems(Array.isArray(res.items) ? res.items : []);
    } catch (e) {
      if (gen !== genRef.current) return;
      if (isSessionExpired(e)) {
        handleSessionExpired();
        return;
      }
      setConn(isNetworkErr(e) ? 'offline' : 'error');
      setQaError(errText(e));
    } finally {
      if (gen === genRef.current) setQaBusy(false);
    }
  }, [errText, handleSessionExpired, qaBusy, lang]);

  const toggleQa = () => {
    const next = !qaOpen;
    setQaOpen(next);
    // Ek time ek hi panel select — Q&A khule to History band.
    if (next) setHistoryOpen(false);
    if (next && qaItems === null && !qaBusy) void loadQa();
  };

  const askQa = (item: HelpBotQaItem) => {
    setQaOpen(false);
    if (!item.q?.trim() || !item.a?.trim()) return;
    // Busy ke beech Q&A jawab ghusne se kram ulajhta tha (audit
    // low) — jawab aane ke baad kram se judta hai.
    if (busyRef.current) {
      qaQueue.current = [...qaQueue.current, item];
      showToast(t('help.qa_queued'), 'success');
      return;
    }
    setMessages((list) => [
      ...list,
      { id: newId(), role: 'owner', text: item.q },
      { id: newId(), role: 'bot', text: item.a },
    ]);
    // Q&A bhi history me save — app band karke kholo to ye
    // sawaal-jawab bhi wapas dikhega.
    void hbApi
      .helpBotQaSave(item.q, item.a, lang, {
        chatId: chatIdRef.current,
      })
      .then((r) => noteChat(r))
      .catch(() => undefined);
  };

  // Change lagne/undo ke baad judi screens ka cache taaza —
  // purani price/staff kahin na dikhe (audit medium).
  const invalidateAfterChange = useCallback(() => {
    for (const key of [
      ['home'], ['bookings'], ['booking'], ['approvals'], ['leads'],
      ['notifications'], ['more'],
    ]) {
      void qc.invalidateQueries({ queryKey: key });
    }
  }, [qc]);

  // Card ke action ki key ek baar banti hai, retry/Haan-dobara
  // par wahi jati hai (H15).
  const actionKey = (kind: string, id: number | string): string => {
    const mapKey = `${kind}:${String(id)}`;
    const existing = actionKeys.current.get(mapKey);
    if (existing) return existing;
    const key = newIdempotencyKey();
    actionKeys.current.set(mapKey, key);
    return key;
  };

  const confirmDraft = (msg: ChatMsg) => {
    if (!msg.draft || msg.draftState !== 'pending' || busyRef.current) return;
    if (sessionExpired) return;
    const draftId = msg.draft.id;
    const key = actionKey('confirm', draftId);
    const attempt = () => {
      patchMsg(msg.id, { draftState: 'confirming' });
      return runBusy(
        'confirm',
        async (signal) => {
          const res = await hbApi.helpBotDraftConfirm(draftId, lang, {
            idempotencyKey: key,
            signal,
            chatId: chatIdRef.current,
          });
          noteChat(res);
          // Success sirf backend success par — card tabhi confirmed.
          patchMsg(msg.id, {
            draftState: 'confirmed',
            changeId: res.change_id,
            canUndo: res.can_undo !== false,
          });
          setMessages((list) => [
            ...list,
            {
              id: newId(),
              role: 'bot',
              text: (res.reply ?? '').trim() || t('help.confirmed'),
            },
          ]);
          invalidateAfterChange();
          showToast(t('help.confirmed'), 'success');
        },
        (failMsg, e) => {
          if (isDraftExpired(e)) {
            // H11: card band, "samay khatam, dobara bolo" +
            // ek-tap naya draft card par hi dikhta hai.
            patchMsg(msg.id, { draftState: 'expired' });
            return true;
          }
          patchMsg(msg.id, { draftState: 'pending' });
          setFailed({ message: failMsg, retry: () => void attempt() });
          return false;
        },
        () => void attempt(),
        () => patchMsg(msg.id, { draftState: 'pending' }),
      );
    };
    void attempt();
  };

  const rejectDraft = (msg: ChatMsg) => {
    if (!msg.draft || msg.draftState !== 'pending' || busyRef.current) return;
    if (sessionExpired) return;
    const draftId = msg.draft.id;
    const key = actionKey('reject', draftId);
    // Nahi server par bhi draft band karta hai (audit medium) —
    // dusri jagah se wahi draft confirm nahi ho sakta.
    const attempt = () => {
      patchMsg(msg.id, { draftState: 'rejecting' });
      return runBusy(
        'reject',
        async (signal) => {
          const res = hbApi.helpBotDraftReject
            ? await hbApi.helpBotDraftReject(draftId, lang, {
                idempotencyKey: key,
                signal,
                chatId: chatIdRef.current,
              })
            : null;
          noteChat(res);
          patchMsg(msg.id, { draftState: 'rejected' });
          setMessages((list) => [
            ...list,
            {
              id: newId(),
              role: 'bot',
              text: (res?.reply ?? '').trim() || t('help.rejected'),
            },
          ]);
        },
        (failMsg, e) => {
          if (isDraftExpired(e)) {
            patchMsg(msg.id, { draftState: 'expired' });
            return true;
          }
          patchMsg(msg.id, { draftState: 'pending' });
          setFailed({ message: failMsg, retry: () => void attempt() });
          return false;
        },
        () => void attempt(),
        () => patchMsg(msg.id, { draftState: 'pending' }),
      );
    };
    void attempt();
  };

  const undoChange = (msg: ChatMsg) => {
    if (msg.changeId === undefined || msg.draftState !== 'confirmed') return;
    if (busyRef.current || sessionExpired) return;
    const changeId = msg.changeId;
    const key = actionKey('undo', changeId);
    const attempt = () => {
      patchMsg(msg.id, { draftState: 'undoing' });
      return runBusy(
        'undo',
        async (signal) => {
          const res = await hbApi.helpBotChangeUndo(changeId, lang, {
            idempotencyKey: key,
            signal,
            chatId: chatIdRef.current,
          });
          noteChat(res);
          patchMsg(msg.id, { draftState: 'undone', canUndo: false });
          setMessages((list) => [
            ...list,
            {
              id: newId(),
              role: 'bot',
              text: (res.reply ?? '').trim() || t('help.undone'),
            },
          ]);
          invalidateAfterChange();
          showToast(t('help.undone'), 'success');
        },
        (failMsg) => {
          patchMsg(msg.id, { draftState: 'confirmed' });
          setFailed({ message: failMsg, retry: () => void attempt() });
          return false;
        },
        () => void attempt(),
        () => patchMsg(msg.id, { draftState: 'confirmed' }),
      );
    };
    void attempt();
  };

  // Expire hue draft se ek-tap naya draft (H11): asal baat
  // dobara jati hai, nayi idempotency key ke saath. Asal baat
  // pata na ho (server se wapas aaya draft) to typing bar par
  // le jao aur saaf bolo.
  const draftAgain = (msg: ChatMsg) => {
    if (busyRef.current || sessionExpired) return;
    if (msg.sourcePhoto) {
      sendPhoto(msg.sourcePhoto);
    } else if (msg.sourceText) {
      sendText(msg.sourceText);
    } else {
      setMessages((list) => [
        ...list,
        { id: newId(), role: 'bot', text: t('help.draft_again_type') },
      ]);
      inputRef.current?.focus();
    }
  };

  // Nayi chat confirm — bada safed Alert nahi, professional
  // centred modal (ConfirmPopup). Bahar tap/back = band,
  // chat clear nahi hoti.
  const newChat = () => {
    if (busyRef.current || recording || transcribing) return;
    setNewChatOpen(true);
  };

  const confirmNewChat = () => {
    setNewChatOpen(false);
    // Generation badha kar saaf — der se aaya purana jawab nayi
    // baat me nahi ghusega (C3). Purani baat History me server
    // par save rehti hai; nayi khaali chat server par banti hai
    // taaki app dobara kholne par purani baat khud na khul jaye.
    bumpHelpBotGeneration();
    resetChat(true);
    const gen = genRef.current;
    void hbApi
      .helpBotNewChat(lang)
      .then((res) => {
        if (gen !== genRef.current) return;
        const id = res.chat_id ?? res.chat?.id;
        if (id) {
          chatIdRef.current = id;
          setChatId(id);
        }
        void refreshChats();
      })
      .catch(() => undefined);
  };

  const toggleHistory = () => {
    const next = !historyOpen;
    setHistoryOpen(next);
    if (next) {
      setQaOpen(false);
      setHistoryBusy(true);
      void refreshChats().finally(() => setHistoryBusy(false));
    }
  };

  const openChat = (chat: HelpBotChat) => {
    if (busyRef.current || sessionExpired) return;
    setHistoryOpen(false);
    if (chat.id === chatIdRef.current) return;
    const gen = genRef.current;
    setHistoryBusy(true);
    void hbApi
      .helpBotChat(chat.id, lang)
      .then((res) => {
        if (gen !== genRef.current) return;
        if (!applyHistory(res)) {
          showToast(t('help.chat_open_failed'), 'error');
        }
      })
      .catch((e) => {
        if (gen !== genRef.current) return;
        if (isSessionExpired(e)) handleSessionExpired();
        else showToast(t('help.chat_open_failed'), 'error');
      })
      .finally(() => setHistoryBusy(false));
  };

  const confirmDeleteChat = () => {
    const target = deleteTarget;
    setDeleteTarget(null);
    if (!target) return;
    const gen = genRef.current;
    void hbApi
      .helpBotDeleteChat(target.id, lang)
      .then(async () => {
        if (gen !== genRef.current) return;
        showToast(t('help.chat_deleted'), 'success');
        if (target.id === chatIdRef.current) {
          // Khuli chat delete hui — sabse nayi bachi chat ya
          // khaali welcome; pending draft server se wapas.
          bumpHelpBotGeneration();
          resetChat(true);
          await loadState(true, true);
        } else {
          await refreshChats();
        }
      })
      .catch((e) => {
        if (gen !== genRef.current) return;
        if (isSessionExpired(e)) handleSessionExpired();
        else showToast(errText(e), 'error');
      });
  };

  // Chips kaam ke (audit medium): daam wala example, timing aur
  // holiday chip bhi; pehle message ke baad bhi neeche rehte hain.
  const chips = [
    t('help.chip_price_example'),
    t('help.chip_timing'),
    t('help.chip_holiday'),
    t('help.chip_staff_example'),
    t('help.chip_reminder'),
  ];
  const empty = messages.every((m) => m.kind === 'welcome');
  const hasPendingDraft = messages.some((m) => m.draftState === 'pending');
  const sendDisabled =
    busy ||
    recording ||
    transcribing ||
    sessionExpired ||
    (!photo && !input.trim());

  const renderDraft = (msg: ChatMsg) => {
    const draft = msg.draft;
    if (!draft) return null;
    const state = msg.draftState ?? 'pending';
    const done = state === 'confirmed' || state === 'undoing' || state === 'undone';
    const warnings = (draft.warnings ?? []).filter(
      (w) => typeof w === 'string' && w.trim(),
    );
    // Backend kabhi khaali purani value ko "None" shabd bana kar
    // bhej deta hai — wo asal purana value nahi hai. Khaali maano:
    // card par na "None" dikhe, na us par strikethrough lage.
    // 0 asal value hai, khaali nahi.
    const cleanVal = (v: unknown): string => {
      if (v === null || v === undefined) return '';
      const s = String(v).trim();
      return s === 'None' || s === 'null' || s === 'undefined' || s === '—'
        ? ''
        : s;
    };
    const hourRows = (draft.hours ?? []).filter(
      (h) => cleanVal(h.old) !== cleanVal(h.new),
    );
    const closedNames = (draft.closed_days ?? [])
      .map((h) => h.label ?? h.day ?? '')
      .filter(Boolean);
    const hasContent =
      (draft.changes ?? []).length > 0 ||
      (draft.removed_services ?? []).length > 0 ||
      (Array.isArray(draft.profile_changes)
        ? draft.profile_changes.length > 0
        : !!draft.profile_changes &&
          Object.keys(draft.profile_changes).length > 0) ||
      !!draft.audience_change ||
      (draft.faqs ?? []).length > 0 ||
      hourRows.length > 0 ||
      closedNames.length > 0;
    const expiresAt = draft.expires_at ? Date.parse(draft.expires_at) : NaN;
    const expiredByClock =
      state === 'pending' && !Number.isNaN(expiresAt) && nowMs > expiresAt;
    const showExpired = state === 'expired' || expiredByClock;
    const expiryText =
      !Number.isNaN(expiresAt) && !done && state !== 'rejected'
        ? t('help.draft_expires', {
            when: new Date(expiresAt).toLocaleString(
              lang === 'hindi' ? 'hi-IN' : 'en-IN',
              {
                day: 'numeric',
                month: 'short',
                hour: 'numeric',
                minute: '2-digit',
              },
            ),
          })
        : '';
    // Purana ho tabhi kata hua purana + arrow; purana na ho
    // (nayi cheez jud rahi hai) to sirf naya value, saaf.
    // Naya khaali ho to sirf kata hua purana (hataya ja raha hai).
    const oldNew = (oldV: unknown, newV: unknown) => {
      const oldS = cleanVal(oldV);
      const newS = cleanVal(newV);
      return (
        <View style={styles.changeValues}>
          {oldS ? (
            <Text
              style={styles.changeOld}
              accessibilityLabel={`${t('help.old_value')}: ${oldS}`}
            >
              {oldS}
            </Text>
          ) : null}
          {oldS && newS ? (
            <Ionicons name="arrow-forward" size={15} color={colors.faint} />
          ) : null}
          {newS || !oldS ? (
            <Text
              style={styles.changeNew}
              accessibilityLabel={`${t('help.new_value')}: ${newS || '—'}`}
            >
              {newS || '—'}
            </Text>
          ) : null}
        </View>
      );
    };
    return (
      <View style={[styles.draftCard, done && styles.draftCardDone]}>
        <View style={styles.draftHead}>
          <Ionicons
            name={done ? 'checkmark-circle' : 'document-text-outline'}
            size={18}
            color={done ? colors.ok : colors.brandDeep}
          />
          <Text style={styles.draftLabel}>{t('help.draft_label')}</Text>
        </View>
        {draft.title ? <Text style={styles.draftTitle}>{draft.title}</Text> : null}
        {/* C4: server ki saari warnings card par patti me —
            aadha padha PDF poora na lage. */}
        {warnings.length ? (
          <View style={styles.warnBox} accessibilityRole="alert">
            <View style={styles.warnHead}>
              <Ionicons name="warning-outline" size={17} color="#9A6200" />
              <Text style={styles.warnTitle}>{t('help.warnings_title')}</Text>
            </View>
            {warnings.map((w, i) => (
              <Text key={i} style={styles.warnText}>
                • {w}
              </Text>
            ))}
          </View>
        ) : null}
        {(draft.changes ?? []).map((change, i) => (
          <View key={i} style={styles.changeRow}>
            <Text style={styles.changeLabel}>{change.label}</Text>
            {oldNew(change.old, change.new)}
          </View>
        ))}
        {hourRows.map((h, i) => (
          <View key={`h${i}`} style={styles.changeRow}>
            <Text style={styles.changeLabel}>
              {t('help.hours_label')}: {h.label ?? h.day ?? ''}
            </Text>
            {oldNew(h.old, h.new)}
          </View>
        ))}
        {/* Audit3-C: hours ke saath band din bhi dikhe — pehle
            hourRows hote hi band-din row chhup jati thi aur
            owner bina dekhe Haan kar deta tha. */}
        {closedNames.length ? (
          <View style={styles.changeRow}>
            <Text style={styles.changeLabel}>{t('help.closed_days_label')}</Text>
            <Text style={styles.changeNew}>{closedNames.join(', ')}</Text>
          </View>
        ) : null}
        {(draft.removed_services ?? []).length ? (
          <View style={styles.changeRow}>
            <Text style={styles.changeLabel}>{t('audit.removed_services')}</Text>
            <Text style={styles.changeNew}>
              {(draft.removed_services ?? [])
                .map((r) => cleanVal(typeof r === 'string' ? r : r.name) || '—')
                .join(', ')}
            </Text>
          </View>
        ) : null}
        {Array.isArray(draft.profile_changes)
          ? draft.profile_changes.map((change, i) => (
              <View key={`p${i}`} style={styles.changeRow}>
                <Text style={styles.changeLabel}>
                  {t('audit.profile_changes')}: {change.label}
                </Text>
                {oldNew(change.old, change.new)}
              </View>
            ))
          : draft.profile_changes
            ? Object.entries(draft.profile_changes).map(([k, v]) => (
                <View key={`p-${k}`} style={styles.changeRow}>
                  <Text style={styles.changeLabel}>
                    {t('audit.profile_changes')}: {k}
                  </Text>
                  <Text style={styles.changeNew}>{cleanVal(v) || '—'}</Text>
                </View>
              ))
            : null}
        {draft.audience_change ? (
          <View style={styles.changeRow}>
            <Text style={styles.changeLabel}>{t('audit.audience_change')}</Text>
            {typeof draft.audience_change === 'string' ? (
              <Text style={styles.changeNew}>
                {cleanVal(draft.audience_change) || '—'}
              </Text>
            ) : (
              oldNew(draft.audience_change.old, draft.audience_change.new)
            )}
          </View>
        ) : null}
        {(draft.faqs ?? []).map((faq, i) => (
          <View key={`f${i}`} style={styles.changeRow}>
            <Text style={styles.changeLabel}>{faq.q ?? faq.question ?? 'FAQ'}</Text>
            <Text style={styles.changeNew}>
              {t('audit.faq_answer')}: {cleanVal(faq.answer ?? faq.a) || '—'}
            </Text>
          </View>
        ))}
        {expiryText && !showExpired ? (
          <Text style={styles.expiryText}>{expiryText}</Text>
        ) : null}
        {showExpired ? (
          <>
            <Text style={styles.draftStateText}>{t('help.draft_expired')}</Text>
            <Pressable
              onPress={() => draftAgain(msg)}
              disabled={busy || sessionExpired}
              accessibilityRole="button"
              accessibilityLabel={t('help.draft_again')}
              hitSlop={6}
              style={({ pressed }) => [
                styles.draftAgainBtn,
                pressed && styles.pressed,
              ]}
            >
              <Ionicons name="refresh-outline" size={17} color={colors.brandDeep} />
              <Text style={styles.draftAgainText}>{t('help.draft_again')}</Text>
            </Pressable>
          </>
        ) : state === 'pending' || state === 'confirming' || state === 'rejecting' ? (
          <>
            <BoldText text={t('help.draft_note')} style={styles.draftNote} />
            {!hasContent ? (
              <Text style={styles.draftStateText}>{t('help.draft_empty')}</Text>
            ) : null}
            {/* Haan/Nahi barabar vajan — design Haan ki taraf
                nahi dhakelta (audit low). */}
            <View style={styles.draftBtns}>
              <Pressable
                onPress={() => confirmDraft(msg)}
                disabled={state !== 'pending' || busy || !hasContent}
                accessibilityRole="button"
                accessibilityLabel={t('help.haan')}
                hitSlop={6}
                accessibilityState={{
                  disabled: state !== 'pending' || busy || !hasContent,
                }}
                style={({ pressed }) => [styles.haanWrap, pressed && styles.pressed]}
              >
                {hasContent ? (
                  <Gradient colors={GRADIENTS.primary} style={styles.haanBtn}>
                    {state === 'confirming' ? (
                      <ActivityIndicator color="#fff" size="small" />
                    ) : (
                      <Ionicons name="checkmark" size={18} color="#fff" />
                    )}
                    <Text style={styles.haanText}>
                      {state === 'confirming' ? t('help.confirming') : t('help.haan')}
                    </Text>
                  </Gradient>
                ) : (
                  <View style={[styles.haanBtn, styles.haanBtnOff]}>
                    <Ionicons name="checkmark" size={18} color="#fff" />
                    <Text style={styles.haanText}>{t('help.haan')}</Text>
                  </View>
                )}
              </Pressable>
              <Pressable
                onPress={() => rejectDraft(msg)}
                disabled={state !== 'pending' || busy}
                accessibilityRole="button"
                accessibilityLabel={t('help.nahi')}
                hitSlop={6}
                accessibilityState={{ disabled: state !== 'pending' || busy }}
                style={({ pressed }) => [styles.nahiBtn, pressed && styles.pressed]}
              >
                {state === 'rejecting' ? (
                  <ActivityIndicator color={colors.brandDeep} size="small" />
                ) : (
                  <Ionicons name="close" size={18} color={colors.brandDeep} />
                )}
                <Text style={styles.nahiText}>
                  {state === 'rejecting' ? t('help.rejecting') : t('help.nahi')}
                </Text>
              </Pressable>
            </View>
          </>
        ) : state === 'rejected' ? (
          <Text style={styles.draftStateText}>{t('help.rejected')}</Text>
        ) : (
          <View style={styles.draftBtns}>
            <View style={styles.donePill}>
              <Ionicons name="checkmark-circle" size={16} color={colors.ok} />
              <Text style={styles.donePillText}>
                {state === 'undone' ? t('help.undone') : t('help.confirmed')}
              </Text>
            </View>
            {state !== 'undone' && msg.canUndo && msg.changeId !== undefined ? (
              <Pressable
                onPress={() => undoChange(msg)}
                disabled={state === 'undoing' || busy}
                accessibilityRole="button"
                accessibilityLabel={t('help.undo')}
                hitSlop={6}
                style={({ pressed }) => [styles.undoBtn, pressed && styles.pressed]}
              >
                {state === 'undoing' ? (
                  <ActivityIndicator color={colors.brandDeep} size="small" />
                ) : (
                  <Ionicons name="arrow-undo-outline" size={16} color={colors.brandDeep} />
                )}
                <Text style={styles.undoText}>
                  {state === 'undoing' ? t('help.undoing') : t('help.undo')}
                </Text>
              </Pressable>
            ) : null}
          </View>
        )}
      </View>
    );
  };

  return (
    <View
      ref={kbRootRef}
      onLayout={onKbRootLayout}
      style={[styles.root, { paddingBottom: kbPad }]}
    >
      {/* Chat header do line ka hai (30 Dec bug: History judne se
          ek hi line me sab thoonsne par bot ka naam ek-ek akshar
          toot gaya tha). Pehli line sirf pehchan: logo + naam +
          online. Dusri line sirf action button, sab barabar
          chaade. Naam ko kabhi sikudna hi nahi padta. */}
      <View style={styles.chatHead}>
        <View style={styles.chatHeadTop}>
          <View style={styles.chatHeadLogo}>
            <HelpBotLogo size={42} variant="orb" />
            <View
              style={[
                styles.onlineDot,
                conn === 'busy' && styles.dotBusy,
                conn === 'offline' && styles.dotOffline,
                (conn === 'error' || conn === 'checking') && styles.dotGrey,
              ]}
            />
          </View>
          <View style={styles.chatHeadMain}>
            <Text style={styles.botName} numberOfLines={1} ellipsizeMode="tail">
              {t('help.title')}
            </Text>
            <Text
              numberOfLines={1}
              ellipsizeMode="tail"
              style={[
                styles.onlineText,
                conn === 'busy' && styles.statusBusyText,
                conn === 'offline' && styles.statusBadText,
                (conn === 'error' || conn === 'checking') && styles.statusGreyText,
              ]}
              accessibilityLabel={
                conn === 'online'
                  ? t('help.online')
                  : conn === 'busy'
                    ? t('help.status_busy')
                    : conn === 'offline'
                      ? t('help.status_offline')
                      : conn === 'error'
                        ? t('help.status_error')
                        : t('help.status_checking')
              }
            >
              {conn === 'online'
                ? t('help.online')
                : conn === 'busy'
                  ? t('help.status_busy')
                  : conn === 'offline'
                    ? t('help.status_offline')
                    : conn === 'error'
                      ? t('help.status_error')
                      : t('help.status_checking')}
            </Text>
          </View>
        </View>
        {/* Dusri line: History / Q&A / Nayi baat — teeno flex:1,
            barabar chaade, 44px unche. History wala button yahi
            pehle number par judta hai (styles.qaBtn jaisa hi
            headActionBtn use kare); do button hon ya teen, naam
            wali line par koi asar nahi padta. */}
        <View style={styles.chatHeadActions}>
          <Pressable
            onPress={toggleHistory}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={t('help.history_title')}
            accessibilityState={{ expanded: historyOpen }}
            style={({ pressed }) => [
              styles.qaBtn,
              historyOpen && styles.qaBtnOn,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons
              name="time-outline"
              size={15}
              color={historyOpen ? '#fff' : colors.brandDeep}
            />
            <Text
              style={[styles.qaBtnText, historyOpen && styles.qaBtnTextOn]}
              numberOfLines={1}
            >
              {t('help.history')}
            </Text>
          </Pressable>
          <Pressable
            onPress={toggleQa}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={t('help.qa_title')}
            accessibilityState={{ expanded: qaOpen }}
            style={({ pressed }) => [
              styles.qaBtn,
              qaOpen && styles.qaBtnOn,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons
              name="help-circle-outline"
              size={15}
              color={qaOpen ? '#fff' : colors.brandDeep}
            />
            <Text
              style={[styles.qaBtnText, qaOpen && styles.qaBtnTextOn]}
              numberOfLines={1}
            >
              {t('help.qa')}
            </Text>
          </Pressable>
          <Pressable
            onPress={newChat}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={t('help.new_chat')}
            accessibilityState={{ disabled: busy || recording || transcribing }}
            style={({ pressed }) => [
              styles.headNewBtn,
              (busy || recording || transcribing) && styles.composerBtnOff,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons name="refresh-outline" size={15} color={colors.brandDeep} />
            <Text style={styles.headNewText} numberOfLines={1}>
              {t('help.new_chat_short')}
            </Text>
          </Pressable>
        </View>
      </View>

      <ScrollView
        ref={(r: unknown) => {
          scrollRef.current = r as typeof scrollRef.current;
        }}
        style={styles.scroll}
        contentContainerStyle={styles.sheet}
        keyboardShouldPersistTaps="handled"
      >
        {empty ? (
          <View style={styles.chipsWrap}>
            <Text style={styles.chipsLabel}>{t('help.try_these')}</Text>
            <View style={styles.chips}>
              {chips.map((chip) => (
                <Pressable
                  key={chip}
                  onPress={() => sendText(chip)}
                  disabled={busy}
                  accessibilityRole="button"
                  accessibilityLabel={chip}
                  hitSlop={6}
                  style={({ pressed }) => [styles.chip, pressed && styles.pressed]}
                >
                  <Text style={styles.chipText}>{chip}</Text>
                </Pressable>
              ))}
            </View>
          </View>
        ) : null}

        {messages.map((msg) =>
          msg.kind === 'welcome' ? (
            <View key={msg.id} style={styles.botRow}>
              <View style={styles.miniAvatarWrap}><HelpBotLogo size={26} variant="orb" /></View>
              <View style={styles.botBubble}>
                <BoldText text={t('help.welcome')} style={styles.botText} />
              </View>
            </View>
          ) : msg.role === 'owner' ? (
            <View key={msg.id} style={styles.ownerRow}>
              <Gradient colors={GRADIENTS.primary} style={styles.ownerBubble}>
                {msg.photoUri ? (
                  <Image
                    source={{ uri: msg.photoUri }}
                    style={styles.bubblePhoto}
                    resizeMode="cover"
                    accessibilityLabel={t('help.photo_msg')}
                  />
                ) : null}
                <Text style={styles.ownerText}>{msg.text}</Text>
              </Gradient>
            </View>
          ) : (
            <View key={msg.id} style={styles.botRow}>
              <View style={styles.miniAvatarWrap}><HelpBotLogo size={26} variant="orb" /></View>
              <View style={styles.botCol}>
                {msg.text ? (
                  <View style={styles.botBubble}>
                    <BoldText text={msg.text} style={styles.botText} />
                  </View>
                ) : null}
                {renderDraft(msg)}
              </View>
            </View>
          ),
        )}

        {busy ? (
          <View
            style={styles.botRow}
            accessibilityLabel={
              busyKind === 'confirm'
                ? t('help.confirming')
                : busyKind === 'undo'
                  ? t('help.undoing')
                  : busyKind === 'reject'
                    ? t('help.rejecting')
                    : t('help.typing')
            }
          >
            <View style={styles.miniAvatarWrap}><HelpBotLogo size={26} variant="orb" /></View>
            <View style={[styles.botBubble, styles.typingBubble]}>
              <TypingDots />
              <Text style={styles.typingText}>
                {busyKind === 'confirm'
                  ? t('help.confirming')
                  : busyKind === 'undo'
                    ? t('help.undoing')
                    : busyKind === 'reject'
                      ? t('help.rejecting')
                      : t('help.typing')}
              </Text>
              <Pressable
                onPress={cancelBusy}
                accessibilityRole="button"
                accessibilityLabel={t('help.cancel')}
                hitSlop={8}
                style={({ pressed }) => [
                  styles.typingCancel,
                  pressed && styles.pressed,
                ]}
              >
                <Text style={styles.typingCancelText}>{t('help.cancel')}</Text>
              </Pressable>
            </View>
          </View>
        ) : null}
      </ScrollView>

      {/* 30 second se zyada der — saaf sandesh + cancel (H16) */}
      {busy && slow ? (
        <View style={styles.slowBar} accessibilityRole="alert">
          <Ionicons name="time-outline" size={18} color="#9A6200" />
          <Text style={styles.slowText}>{t('help.slow')}</Text>
          <Pressable
            onPress={cancelBusy}
            accessibilityRole="button"
            accessibilityLabel={t('help.cancel')}
            hitSlop={6}
            style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
          >
            <Text style={styles.retryText}>{t('help.cancel')}</Text>
          </Pressable>
        </View>
      ) : null}

      {/* H14: session khatam — chat saaf hai, login ka raasta */}
      {sessionExpired ? (
        <View style={styles.failBar} accessibilityRole="alert">
          <Ionicons name="alert-circle-outline" size={18} color={colors.bad} />
          <Text style={styles.failText}>{t('help.session_expired')}</Text>
          <Pressable
            onPress={() => {
              if (!notifyHelpBotSessionExpired()) {
                showToast(t('help.session_login_hint'), 'error');
              }
            }}
            accessibilityRole="button"
            accessibilityLabel={t('help.session_login')}
            hitSlop={6}
            style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
          >
            <Text style={styles.retryText}>{t('help.session_login')}</Text>
          </Pressable>
        </View>
      ) : null}

      {/* History panel — purani chat kholo, aage baat karo,
          ya delete karo. Server par save hai, app band karke
          kholne par bhi rehti hai. */}
      {historyOpen ? (
        <View style={styles.qaPanel}>
          <Text style={styles.qaTitle}>{t('help.history_title')}</Text>
          <Text style={styles.qaHint}>{t('help.history_hint')}</Text>
          {historyBusy && chats.length === 0 ? (
            <View style={styles.qaLoading}>
              <ActivityIndicator color={colors.brand} size="small" />
              <Text style={styles.qaHint}>
                {t('help.history_loading')}
              </Text>
            </View>
          ) : chats.length === 0 ? (
            <View style={styles.historyEmpty}>
              <Ionicons
                name={historyError ? 'cloud-offline-outline' : 'time-outline'}
                size={26}
                color={colors.muted}
              />
              <Text style={styles.historyEmptyText}>
                {t(historyError ? 'help.history_failed' : 'help.history_empty')}
              </Text>
              {historyError ? (
                <Pressable
                  onPress={() => {
                    setHistoryBusy(true);
                    void refreshChats().finally(() => setHistoryBusy(false));
                  }}
                  accessibilityRole="button"
                  accessibilityLabel={t('help.retry')}
                  hitSlop={8}
                  style={({ pressed }) => [
                    styles.historyRetry,
                    pressed && styles.pressed,
                  ]}
                >
                  <Text style={styles.qaBtnText}>{t('help.retry')}</Text>
                </Pressable>
              ) : null}
            </View>
          ) : (
            <ScrollView style={styles.qaList} nestedScrollEnabled>
              {chats.map((chat) => (
                <View
                  key={chat.id}
                  style={[
                    styles.qaRow,
                    chat.id === chatId && styles.historyRowOn,
                  ]}
                >
                  <Pressable
                    onPress={() => openChat(chat)}
                    accessibilityRole="button"
                    accessibilityLabel={
                      chat.title || t('help.history_untitled')
                    }
                    style={({ pressed }) => [
                      styles.historyMain,
                      pressed && styles.qaRowPressed,
                    ]}
                  >
                    <Ionicons
                      name="chatbubble-ellipses-outline"
                      size={18}
                      color={colors.accentDeep}
                    />
                    <View style={styles.historyText}>
                      <Text style={styles.qaQ} numberOfLines={1}>
                        {chat.title || t('help.history_untitled')}
                      </Text>
                      <Text style={styles.historySub} numberOfLines={1}>
                        {t('help.history_msgs', {
                          n: String(chat.message_count ?? 0),
                        })}
                        {chat.preview ? ` · ${chat.preview}` : ''}
                      </Text>
                    </View>
                  </Pressable>
                  <Pressable
                    onPress={() => setDeleteTarget(chat)}
                    accessibilityRole="button"
                    accessibilityLabel={t('help.delete_chat')}
                    hitSlop={8}
                    style={({ pressed }) => [
                      styles.historyDelete,
                      pressed && styles.pressed,
                    ]}
                  >
                    <Ionicons
                      name="trash-outline"
                      size={19}
                      color={colors.bad}
                    />
                  </Pressable>
                </View>
              ))}
            </ScrollView>
          )}
        </View>
      ) : null}

      {/* Q&A panel — sawaal tap, jawab chat me */}
      {qaOpen ? (
        <View style={styles.qaPanel}>
          <Text style={styles.qaTitle}>{t('help.qa_title')}</Text>
          <Text style={styles.qaHint}>{t('help.qa_hint')}</Text>
          {qaBusy ? (
            <View style={styles.qaLoading}>
              <ActivityIndicator color={colors.brand} size="small" />
              <Text style={styles.qaHint}>{t('help.qa_loading')}</Text>
            </View>
          ) : qaError ? (
            <View style={styles.qaLoading}>
              <Text style={styles.qaErrorText}>{qaError}</Text>
              <Pressable
                onPress={() => void loadQa()}
                accessibilityRole="button"
                accessibilityLabel={t('help.retry')}
                hitSlop={6}
                style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
              >
                <Text style={styles.retryText}>{t('help.retry')}</Text>
              </Pressable>
            </View>
          ) : !qaItems || qaItems.length === 0 ? (
            <Text style={styles.qaHint}>{t('help.qa_empty')}</Text>
          ) : (
            <ScrollView style={styles.qaList} nestedScrollEnabled>
              {qaItems.map((item, i) => (
                <Pressable
                  key={`${i}-${item.q}`}
                  onPress={() => askQa(item)}
                  accessibilityRole="button"
                  accessibilityLabel={item.q}
                  style={({ pressed }) => [styles.qaRow, pressed && styles.qaRowPressed]}
                >
                  <Ionicons name="help-circle-outline" size={18} color={colors.accentDeep} />
                  <Text style={styles.qaQ}>{item.q}</Text>
                  <Ionicons name="chevron-forward" size={16} color={colors.faint} />
                </Pressable>
              ))}
            </ScrollView>
          )}
        </View>
      ) : null}

      {/* Fail hua kaam — asal wajah + dobara try */}
      {failed ? (
        <View style={styles.failBar} accessibilityRole="alert">
          <Ionicons name="alert-circle-outline" size={18} color={colors.bad} />
          <Text style={styles.failText}>{failed.message}</Text>
          <Pressable
            onPress={() => {
              const retry = failed.retry;
              setFailed(null);
              retry();
            }}
            accessibilityRole="button"
            accessibilityLabel={t('help.retry')}
            hitSlop={6}
            style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
          >
            <Text style={styles.retryText}>{t('help.retry')}</Text>
          </Pressable>
          <Pressable
            onPress={() => setFailed(null)}
            accessibilityRole="button"
            accessibilityLabel={t('common.close')}
            hitSlop={6}
            style={styles.failClose}
          >
            <Ionicons name="close" size={18} color={colors.muted} />
          </Pressable>
        </View>
      ) : null}

      {/* Photo preview + honest caption note */}
      {photo ? (
        <View style={styles.photoBar}>
          {photo.kind === 'pdf' ? (
            <View style={styles.pdfThumb}>
              <Ionicons
                name="document-text-outline"
                size={26}
                color={colors.brandDeep}
              />
            </View>
          ) : (
            <Image
              source={{ uri: photo.uri }}
              style={styles.photoThumb}
              resizeMode="cover"
              accessibilityLabel={t('help.photo_msg')}
            />
          )}
          <View style={styles.photoMain}>
            {photo.kind === 'pdf' ? (
              <>
                <Text style={styles.pdfName} numberOfLines={1}>
                  {photo.name}
                  {photo.size
                    ? ` · ${(photo.size / 1024).toFixed(0)} KB`
                    : ''}
                </Text>
                <BoldText text={t('help.pdf_note')} style={styles.photoNote} />
              </>
            ) : (
              <BoldText text={t('help.photo_note')} style={styles.photoNote} />
            )}
          </View>
          <Pressable
            onPress={() => setPhoto(null)}
            accessibilityRole="button"
            accessibilityLabel={t('help.photo_remove')}
            hitSlop={10}
            style={styles.photoRemove}
          >
            <Ionicons name="close" size={18} color={colors.bad} />
          </Pressable>
        </View>
      ) : null}

      {!empty && !sessionExpired && !recording && !transcribing ? (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          style={styles.chipsRowScroll}
          contentContainerStyle={styles.chipsRow}
          keyboardShouldPersistTaps="handled"
        >
          {chips.map((chip) => (
            <Pressable
              key={chip}
              onPress={() => sendText(chip)}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={chip}
              accessibilityState={{ disabled: busy }}
              hitSlop={6}
              style={({ pressed }) => [
                styles.chip,
                busy && styles.composerBtnOff,
                pressed && styles.pressed,
              ]}
            >
              <Text style={styles.chipText}>{chip}</Text>
            </Pressable>
          ))}
        </ScrollView>
      ) : null}

      {/* Lamba message: counter + hadd par chetaavni (audit medium) */}
      {input.length >= 1600 ? (
        <Text
          style={[
            styles.counterText,
            input.length >= 2000 && styles.counterFull,
          ]}
          accessibilityRole="text"
        >
          {input.length}/2000
          {input.length >= 2000 ? ` — ${t('help.input_full')}` : ''}
        </Text>
      ) : null}

      {/* Typing bar (Antigravity style, Prakash 28 Dec): ek bada
          rounded pill container, andar photo left, beech me badhta
          text, right side mic aur uske paas gol send/next. Sab ek
          hi bar ke andar, bikhre button nahi. Recording me bar ke
          andar hi timer + rokne ka button dikhta hai. */}
      {micFailed && !recording ? (
        <VoiceRetryBar
          lang={lang}
          onRetry={() => {
            setMicFailed(false);
            void toggleMic();
          }}
        />
      ) : null}
      <View style={styles.inputBar}>
        <View style={[styles.composer, recording && styles.composerRecording]}>
          {recording ? (
            <Pressable
              onPress={() => void cancelRecording()}
              accessibilityRole="button"
              accessibilityLabel={t('help.mic_cancel')}
              style={({ pressed }) => [
                styles.composerIconBtn,
                pressed && styles.pressed,
              ]}
            >
              <Ionicons name="close" size={22} color={colors.bad} />
            </Pressable>
          ) : (
            <Pressable
              onPress={askPhotoSource}
              disabled={transcribing || sessionExpired}
              accessibilityRole="button"
              accessibilityLabel={t('help.attach')}
              accessibilityState={{ disabled: transcribing || sessionExpired }}
              style={({ pressed }) => [
                styles.composerIconBtn,
                (transcribing || sessionExpired) && styles.composerBtnOff,
                pressed && styles.pressed,
              ]}
            >
              <Ionicons name="attach-outline" size={22} color={colors.brandDeep} />
            </Pressable>
          )}
          {transcribing ? (
            <View style={styles.recordingBox} accessibilityRole="text">
              <ActivityIndicator color={colors.brandDeep} size="small" />
              <Text style={styles.transcribingText}>
                {t('help.transcribing')}
              </Text>
            </View>
          ) : recording ? (
            <View style={styles.recordingBox} accessibilityRole="text">
              <View style={styles.recordingDot} />
              <Text style={styles.recordTimer}>
                {Math.floor(recordSecs / 60)}:
                {String(recordSecs % 60).padStart(2, '0')}
              </Text>
              <View style={styles.waveform}>
                {levels.map((lv, i) => (
                  <View
                    key={i}
                    style={[
                      styles.waveBar,
                      { height: 4 + lv * 26 },
                      lv > 0.32 && styles.waveBarLoud,
                    ]}
                  />
                ))}
              </View>
            </View>
          ) : (
            <TextInput
              ref={inputRef}
              value={input}
              onChangeText={(v) => {
                if (typeTimer.current) {
                  clearInterval(typeTimer.current);
                  typeTimer.current = null;
                }
                setInput(v);
              }}
              placeholder={photo ? t('help.caption_ph') : t('help.input_ph')}
              placeholderTextColor={colors.faint}
              multiline
              maxLength={2000}
              editable={!sessionExpired}
              accessibilityLabel={t('help.input_ph')}
              style={styles.input}
            />
          )}
          <Pressable
            onPress={() => void toggleMic()}
            disabled={(transcribing || sessionExpired) && !recording}
            accessibilityRole="button"
            accessibilityLabel={recording ? t('help.mic_stop') : t('help.mic')}
            accessibilityState={{ selected: recording }}
            style={({ pressed }) => [
              recording ? styles.stopBtn : styles.composerIconBtn,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons
              name={recording ? 'stop' : 'mic-outline'}
              size={recording ? 18 : 21}
              color={recording ? '#fff' : colors.brandDeep}
            />
          </Pressable>
          {!recording ? (
            <Pressable
              onPress={onSend}
              disabled={sendDisabled}
              accessibilityRole="button"
              accessibilityLabel={t('help.send')}
              style={({ pressed }) => [
                styles.sendWrap,
                pressed && !sendDisabled && styles.pressed,
              ]}
            >
              {sendDisabled && !busy ? (
                <View style={[styles.sendBtn, styles.sendBtnOff]}>
                  <Ionicons name="arrow-up" size={20} color="#fff" />
                </View>
              ) : (
                <Gradient colors={GRADIENTS.primary} style={styles.sendBtn}>
                  {busy ? (
                    <ActivityIndicator color="#fff" size="small" />
                  ) : (
                    <Ionicons name="arrow-up" size={20} color="#fff" />
                  )}
                </Gradient>
              )}
            </Pressable>
          ) : null}
        </View>
      </View>

      {/* Photo source bottom sheet — grab handle, do bade rows
          (gradient icon tile + bold naam + chhoti sub-line),
          neeche halka grey Cancel. Bahar tap / back = band. */}
      <Modal
        visible={photoSheet}
        transparent
        animationType="slide"
        onRequestClose={() => setPhotoSheet(false)}
      >
        <Pressable
          style={styles.sheetBackdrop}
          onPress={() => setPhotoSheet(false)}
          accessibilityRole="button"
          accessibilityLabel={t('help.photo_cancel')}
        >
          <Pressable
            style={styles.photoSheet}
            onPress={() => undefined}
            accessibilityViewIsModal
          >
            <View style={styles.grabHandle} />
            <Text style={styles.sheetTitle}>{t('help.attach')}</Text>
            <Pressable
              onPress={() => choosePhotoSource(false)}
              accessibilityRole="button"
              accessibilityLabel={t('help.gallery')}
              style={({ pressed }) => [
                styles.sheetRow,
                pressed && styles.sheetRowPressed,
              ]}
            >
              <Gradient colors={GRADIENTS.primary} style={styles.sheetIconTile}>
                <Ionicons name="images-outline" size={23} color="#fff" />
              </Gradient>
              <View style={styles.sheetRowMain}>
                <Text style={styles.sheetRowTitle}>{t('help.gallery')}</Text>
                <Text style={styles.sheetRowSub}>{t('help.photo_gallery_sub')}</Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.faint} />
            </Pressable>
            <Pressable
              onPress={() => choosePhotoSource(true)}
              accessibilityRole="button"
              accessibilityLabel={t('help.camera')}
              style={({ pressed }) => [
                styles.sheetRow,
                pressed && styles.sheetRowPressed,
              ]}
            >
              <Gradient colors={GRADIENTS.primary} style={styles.sheetIconTile}>
                <Ionicons name="camera-outline" size={23} color="#fff" />
              </Gradient>
              <View style={styles.sheetRowMain}>
                <Text style={styles.sheetRowTitle}>{t('help.camera')}</Text>
                <Text style={styles.sheetRowSub}>{t('help.photo_camera_sub')}</Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.faint} />
            </Pressable>
            <Pressable
              onPress={choosePdf}
              accessibilityRole="button"
              accessibilityLabel={t('help.pdf')}
              style={({ pressed }) => [
                styles.sheetRow,
                pressed && styles.sheetRowPressed,
              ]}
            >
              <Gradient colors={GRADIENTS.primary} style={styles.sheetIconTile}>
                <Ionicons name="document-text-outline" size={23} color="#fff" />
              </Gradient>
              <View style={styles.sheetRowMain}>
                <Text style={styles.sheetRowTitle}>{t('help.pdf')}</Text>
                <Text style={styles.sheetRowSub}>{t('help.pdf_sub')}</Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.faint} />
            </Pressable>
            <Pressable
              onPress={() => setPhotoSheet(false)}
              accessibilityRole="button"
              accessibilityLabel={t('help.photo_cancel')}
              hitSlop={6}
              style={({ pressed }) => [
                styles.sheetCancel,
                pressed && styles.pressed,
              ]}
            >
              <Text style={styles.sheetCancelText}>{t('help.photo_cancel')}</Text>
            </Pressable>
          </Pressable>
        </Pressable>
      </Modal>

      <ConfirmPopup
        visible={newChatOpen}
        icon="refresh"
        title={`${t('help.new_chat')}?`}
        message={
          hasPendingDraft
            ? `${t('help.new_chat_confirm')} ${t('help.new_chat_draft_note')}`
            : t('help.new_chat_confirm')
        }
        confirmLabel={t('help.new_chat_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={confirmNewChat}
        onCancel={() => setNewChatOpen(false)}
      />

      <ConfirmPopup
        visible={deleteTarget !== null}
        icon="trash"
        danger
        title={t('help.delete_chat_confirm')}
        message={t('help.delete_chat_note')}
        confirmLabel={t('help.delete_chat_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={confirmDeleteChat}
        onCancel={() => setDeleteTarget(null)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  pressed: { transform: [{ scale: 0.96 }], opacity: 0.9 },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  // Header do line: pehli pehchan, dusri action. Ek line me
  // logo+naam+teen button thoonsne se naam ek-ek akshar toot
  // gaya tha — ab naam wali line par button hai hi nahi.
  chatHead: {
    gap: 6,
    paddingHorizontal: 14,
    paddingTop: 8,
    paddingBottom: 8,
    backgroundColor: colors.surface,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
  },
  chatHeadTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  chatHeadLogo: { flexShrink: 0 },
  chatHeadActions: {
    flexDirection: 'row',
    gap: 6,
  },
  botAvatar: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
  onlineDot: {
    position: 'absolute',
    right: 0,
    bottom: 0,
    width: 12,
    height: 12,
    borderRadius: 6,
    backgroundColor: '#22C55E',
    borderWidth: 2.5,
    borderColor: '#fff',
  },
  chatHeadMain: { flex: 1, minWidth: 0 },
  botName: { fontFamily: fonts.bodyBold, fontSize: type.cardTitle, color: colors.brandInk },
  onlineText: { fontFamily: fonts.bodyMedium, fontSize: type.caption, color: colors.ok },
  dotBusy: { backgroundColor: '#F59E0B' },
  dotOffline: { backgroundColor: colors.badSolid },
  dotGrey: { backgroundColor: '#9AA7B8' },
  statusBusyText: { color: '#9A6200' },
  statusBadText: { color: colors.bad },
  statusGreyText: { color: colors.muted },
  headNewBtn: {
    flex: 1,
    minWidth: 0,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
    minHeight: 36,
    paddingVertical: 4,
    paddingHorizontal: 6,
    borderRadius: radius.chip,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: '#fff',
  },
  headNewText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    color: colors.brandDeep,
  },
  qaBtn: {
    flex: 1,
    minWidth: 0,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
    minHeight: 36,
    paddingVertical: 4,
    paddingHorizontal: 6,
    borderRadius: radius.chip,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  // History button ke liye wahi naap — teesra button judte hi
  // teeno barabar chaade ho jayenge, layout dobara nahi badlega.
  headActionBtn: {
    flex: 1,
    minWidth: 0,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
    minHeight: 36,
    paddingVertical: 4,
    paddingHorizontal: 6,
    borderRadius: radius.chip,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  headActionBtnOn: { backgroundColor: colors.brand, borderColor: colors.brand },
  headActionText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    color: colors.brandDeep,
  },
  headActionTextOn: { color: '#fff' },
  qaBtnOn: { backgroundColor: colors.brand, borderColor: colors.brand },
  qaBtnText: { fontFamily: fonts.bodyBold, fontSize: type.caption, color: colors.brandDeep },
  qaBtnTextOn: { color: '#fff' },
  headIconBtn: {
    width: 44,
    height: 44,
    borderRadius: 13,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  scroll: { flex: 1 },
  sheet: {
    padding: 16,
    paddingBottom: 20,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
    gap: 12,
  },
  botRow: { flexDirection: 'row', alignItems: 'flex-end', gap: 8, maxWidth: '92%' },
  botCol: { flex: 1, gap: 8 },
  miniAvatarWrap: { marginBottom: 2 },
  botBubble: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 16,
    borderBottomLeftRadius: 5,
    paddingVertical: 11,
    paddingHorizontal: 14,
    ...shadow.card,
  },
  botText: {
    fontFamily: fonts.body,
    fontSize: type.body,
    lineHeight: 21,
    color: colors.ink2,
  },
  ownerRow: { flexDirection: 'row', justifyContent: 'flex-end' },
  ownerBubble: {
    maxWidth: '85%',
    borderRadius: 16,
    borderBottomRightRadius: 5,
    paddingVertical: 11,
    paddingHorizontal: 14,
    gap: 8,
  },
  ownerText: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.body,
    lineHeight: 21,
    color: '#fff',
  },
  bubblePhoto: { width: 200, height: 150, borderRadius: radius.md },
  chipsWrap: { marginLeft: 34, gap: 6 },
  chipsLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: colors.muted,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: {
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 11,
    paddingVertical: 5,
    borderRadius: radius.chip,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.brandDeep },
  typingBubble: { flexDirection: 'row', alignItems: 'center', gap: 9 },
  typingRow: { flexDirection: 'row', gap: 4, alignItems: 'center' },
  typingDot: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.brand },
  typingText: { fontFamily: fonts.bodyMedium, fontSize: type.small, color: colors.muted },
  typingCancel: {
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 10,
    borderRadius: radius.chip,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  typingCancelText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    color: colors.bad,
  },
  slowBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    marginHorizontal: 12,
    marginTop: 8,
    backgroundColor: '#FFF7E6',
    borderWidth: 1,
    borderColor: '#F2C94C',
    borderRadius: radius.md,
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  slowText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: '#7A4A00' },
  failClose: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipsRowScroll: { flexGrow: 0, backgroundColor: colors.surface },
  chipsRow: {
    flexDirection: 'row',
    gap: 6,
    paddingHorizontal: 12,
    paddingTop: 7,
    paddingBottom: 2,
  },
  counterText: {
    alignSelf: 'flex-end',
    paddingHorizontal: 16,
    paddingTop: 6,
    fontFamily: fonts.bodyMedium,
    fontSize: type.caption,
    color: colors.muted,
    backgroundColor: colors.surface,
  },
  counterFull: { color: colors.bad },
  draftCard: {
    backgroundColor: colors.surface,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: radius.lg,
    padding: 14,
    gap: 10,
    ...shadow.card,
  },
  draftCardDone: { borderColor: '#BBE3C6', backgroundColor: '#FBFEFC' },
  draftHead: { flexDirection: 'row', alignItems: 'center', gap: 7 },
  draftLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    letterSpacing: 0.8,
    textTransform: 'uppercase',
    color: colors.brandDeep,
  },
  draftTitle: { fontFamily: fonts.bodyBold, fontSize: type.cardTitle, color: colors.brandInk },
  changeRow: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.md,
    paddingVertical: 10,
    paddingHorizontal: 12,
    gap: 4,
  },
  changeLabel: { fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.ink2 },
  changeValues: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
  changeOld: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.body,
    color: colors.faint,
    textDecorationLine: 'line-through',
  },
  changeNew: { fontFamily: fonts.bodyBold, fontSize: type.body, color: colors.brandInk },
  warnBox: {
    backgroundColor: '#FFF7E6',
    borderWidth: 1,
    borderColor: '#F2C94C',
    borderRadius: radius.md,
    paddingVertical: 10,
    paddingHorizontal: 12,
    gap: 4,
  },
  warnHead: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  warnTitle: {
    fontFamily: fonts.bodyBold,
    fontSize: type.small,
    color: '#7A4A00',
  },
  warnText: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.small,
    lineHeight: 19,
    color: '#7A4A00',
  },
  expiryText: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.caption,
    color: colors.muted,
  },
  draftAgainBtn: {
    paddingVertical: 9,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    minHeight: 43,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    paddingHorizontal: 14,
  },
  draftAgainText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.small,
    color: colors.brandDeep,
  },
  haanBtnOff: { backgroundColor: '#B9CFE8' },
  draftNote: { fontFamily: fonts.body, fontSize: type.small, lineHeight: 19, color: colors.ink3 },
  draftBtns: { flexDirection: 'row', alignItems: 'center', gap: 8, flexWrap: 'wrap' },
  haanWrap: { flex: 1, minWidth: 150 },
  haanBtn: {
    paddingVertical: 9,
    minHeight: 44,
    borderRadius: radius.md,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    paddingHorizontal: 13,
  },
  haanText: { fontFamily: fonts.bodyBold, fontSize: type.title, color: '#fff' },
  nahiBtn: {
    paddingVertical: 9,
    flex: 1,
    minHeight: 44,
    minWidth: 120,
    flexDirection: 'row',
    gap: 7,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 13,
  },
  nahiText: { fontFamily: fonts.bodyBold, fontSize: type.title, color: colors.brandDeep },
  draftStateText: { fontFamily: fonts.bodyMedium, fontSize: type.small, color: colors.muted },
  donePill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: colors.okBg,
    borderRadius: radius.chip,
    paddingVertical: 8,
    paddingHorizontal: 12,
    flexShrink: 1,
  },
  donePillText: { fontFamily: fonts.bodyBold, fontSize: type.small, color: colors.ok },
  undoBtn: {
    paddingVertical: 9,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: touch.min,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    paddingHorizontal: 14,
  },
  undoText: { fontFamily: fonts.bodyBold, fontSize: type.small, color: colors.brandDeep },
  qaPanel: {
    backgroundColor: colors.surface,
    borderTopWidth: 1,
    borderTopColor: colors.line,
    paddingHorizontal: 16,
    paddingTop: 12,
    paddingBottom: 8,
    maxHeight: 320,
  },
  qaTitle: { fontFamily: fonts.bodyBold, fontSize: type.cardTitle, color: colors.brandInk },
  qaHint: { fontFamily: fonts.bodyMedium, fontSize: type.caption, color: colors.muted, marginTop: 2 },
  historyEmpty: {
    alignItems: 'center',
    gap: 6,
    paddingVertical: 16,
    paddingHorizontal: 12,
  },
  historyEmptyText: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.small,
    color: colors.muted,
    textAlign: 'center',
  },
  historyRetry: {
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 14,
    borderRadius: radius.chip,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  qaLoading: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 14 },
  qaErrorText: { flex: 1, fontFamily: fonts.bodyMedium, fontSize: type.small, color: colors.bad },
  qaList: { marginTop: 8 },
  qaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    minHeight: touch.row,
    paddingVertical: 10,
    paddingHorizontal: 6,
    borderTopWidth: 1,
    borderTopColor: colors.line,
  },
  qaRowPressed: { backgroundColor: colors.surface2 },
  historyRowOn: { backgroundColor: colors.surface2, borderRadius: radius.sm },
  historyMain: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    minHeight: touch.row,
    paddingVertical: 4,
  },
  historyText: { flex: 1, minWidth: 0 },
  historySub: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.caption,
    color: colors.muted,
    marginTop: 2,
  },
  historyDelete: {
    width: 44,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  qaQ: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.body, color: colors.ink2 },
  failBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    marginHorizontal: 12,
    marginTop: 8,
    backgroundColor: colors.badBg,
    borderWidth: 1,
    borderColor: '#F5C6C6',
    borderRadius: radius.md,
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  failText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.bad },
  retryBtn: {
    paddingVertical: 9,
    minHeight: 44,
    justifyContent: 'center',
    borderRadius: radius.sm,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    paddingHorizontal: 12,
  },
  retryText: { fontFamily: fonts.bodyBold, fontSize: type.small, color: colors.brandDeep },
  photoBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
    marginHorizontal: 12,
    marginTop: 8,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.md,
    padding: 10,
  },
  photoThumb: { width: 52, height: 52, borderRadius: radius.sm },
  pdfThumb: {
    width: 52,
    height: 52,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.accentSoft ?? '#EAF3FE',
  },
  pdfName: {
    fontFamily: fonts.bodySemi,
    fontSize: type.small,
    color: colors.ink2,
    marginBottom: 2,
  },
  photoMain: { flex: 1 },
  photoNote: { fontFamily: fonts.body, fontSize: type.caption, lineHeight: 17, color: colors.muted },
  photoRemove: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: colors.badBg,
    alignItems: 'center',
    justifyContent: 'center',
  },
  inputBar: {
    paddingHorizontal: 12,
    paddingTop: 10,
    paddingBottom: 12,
    backgroundColor: colors.surface,
    borderTopWidth: 1,
    borderTopColor: colors.line,
  },
  // Compact rounded typing bar (Antigravity jaisa, Prakash
  // 28 Dec): photo/text/mic/send chaaron ek hi horizontal line
  // par vertically center — bar text se bada ho tab bhi icons
  // neeche nahi chipakte, center rehte hain.
  composer: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 2,
    minHeight: 56,
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.lineStrong,
    borderRadius: 28,
    paddingHorizontal: 7,
    paddingVertical: 7,
    shadowColor: '#0F2D5A',
    shadowOpacity: 0.08,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
    elevation: 2,
  },
  composerRecording: { borderColor: '#F5C6C6', backgroundColor: '#FFF9F9' },
  composerIconBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  composerBtnOff: { opacity: 0.35 },
  stopBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.badSolid,
    shadowColor: colors.badSolid,
    shadowOpacity: 0.35,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 2 },
    elevation: 3,
  },
  recordTimer: {
    fontFamily: fonts.bodySemi,
    fontSize: type.small,
    color: colors.bad,
    minWidth: 34,
  },
  waveform: {
    flex: 1,
    height: 34,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 2,
  },
  waveBar: {
    width: 3,
    borderRadius: 2,
    backgroundColor: '#F0A8A8',
  },
  waveBarLoud: { backgroundColor: colors.badSolid },
  recordingBox: {
    flex: 1,
    minHeight: 40,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    paddingHorizontal: 8,
  },
  recordingDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.badSolid },
  recordingText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.bad },
  transcribingText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.brandDeep },
  input: {
    flex: 1,
    minHeight: 40,
    maxHeight: 104,
    paddingHorizontal: 6,
    paddingTop: 8,
    paddingBottom: 8,
    fontFamily: fonts.body,
    fontSize: 15,
    lineHeight: 21,
    color: colors.ink2,
    textAlignVertical: 'center',
    includeFontPadding: false,
  },
  sendWrap: { borderRadius: 20 },
  sendBtn: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  // Khaali text par halka grey-blue gola, safed arrow saaf dikhe
  // (opacity wala purana tareeka arrow gayab kar deta tha).
  sendBtnOff: { backgroundColor: '#B9CFE8' },
  // Photo bottom sheet — upar gol kone 24, halki shadow,
  // grab handle, bade tappable rows.
  sheetBackdrop: {
    flex: 1,
    backgroundColor: colors.scrim,
    justifyContent: 'flex-end',
  },
  photoSheet: {
    backgroundColor: colors.surface,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    paddingHorizontal: 20,
    paddingTop: 10,
    paddingBottom: 28,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
    shadowColor: '#0F2A50',
    shadowOpacity: 0.18,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: -6 },
    elevation: 12,
  },
  grabHandle: {
    width: 40,
    height: 4.5,
    borderRadius: 3,
    backgroundColor: colors.lineStrong,
    alignSelf: 'center',
    marginBottom: 14,
  },
  sheetTitle: {
    fontFamily: fonts.bodyBold,
    fontSize: type.dialogTitle,
    color: colors.brandInk,
    marginBottom: 6,
  },
  sheetRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    minHeight: 60,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 16,
  },
  sheetRowPressed: { backgroundColor: colors.surface2 },
  sheetIconTile: {
    width: 44,
    height: 44,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sheetRowMain: { flex: 1, minWidth: 0, gap: 2 },
  sheetRowTitle: {
    fontFamily: fonts.bodyBold,
    fontSize: type.title,
    color: colors.brandInk,
  },
  sheetRowSub: {
    fontFamily: fonts.bodyMedium,
    fontSize: type.caption,
    color: colors.muted,
  },
  sheetCancel: {
    marginTop: 8,
    minHeight: 44,
    borderRadius: 14,
    backgroundColor: '#EEF2F7',
    alignItems: 'center',
    justifyContent: 'center',
  },
  sheetCancelText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.title,
    color: colors.ink2,
  },
});
