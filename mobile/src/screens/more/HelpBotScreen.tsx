// Help Bot (Step 7) — owner app ke andar type/voice/photo se bole,
// bot draft card dikhaye, Haan par hi change lage, galti par Undo.
// Sawaal ka jawab Q&A list / backend se hi aata hai, andaza nahi.
// Photo par jhootha "photo padh lunga" claim nahi hai — caption me
// details likhne ki honest line dikhti hai, backend jo bole wahi
// chat me aata hai. Chat sirf app-session ki memory me rehti hai
// (disk/cache par nahi), token kabhi log/cache nahi hota.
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
  KeyboardAvoidingView,
  Modal,
  Platform,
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
  type HelpBotDraft,
  type HelpBotQaItem,
  type HelpBotReply,
} from '../../api/client';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { HelpBotLogo } from '../../components/HelpBotLogo';
import { useQueryClient } from '@tanstack/react-query';

import { useToast } from '../../components/Toast';
import { registerHelpBotClear } from '../../helpBotState';
import { friendlyError, useI18n } from '../../i18n';
import { playSound } from '../../sound';
import { colors, fonts, radius, shadow, touch, type } from '../../theme';

type DraftState =
  | 'pending'
  | 'confirming'
  | 'confirmed'
  | 'rejected'
  | 'undoing'
  | 'undone';

interface ChatMsg {
  id: number;
  role: 'owner' | 'bot';
  text: string;
  photoUri?: string;
  draft?: HelpBotDraft;
  draftState?: DraftState;
  changeId?: number | string;
  canUndo?: boolean;
}

interface PendingPhoto {
  uri: string;
  name: string;
  mimeType: string;
  kind: 'photo' | 'pdf';
  size?: number;
}

// Screen band karke wapas kholo to baat wahi se chale — sirf
// memory me, app band hote hi saaf. Draft ki haalat bhi yahi
// rehti hai taaki confirm hua draft dobara pending na dikhe.
let savedMessages: ChatMsg[] = [];
let nextId = 1;
const newId = () => nextId++;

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
  const [messages, setMessages] = useState<ChatMsg[]>(savedMessages);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [photo, setPhoto] = useState<PendingPhoto | null>(null);
  const [photoSheet, setPhotoSheet] = useState(false);
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [qaOpen, setQaOpen] = useState(false);
  const [qaItems, setQaItems] = useState<HelpBotQaItem[] | null>(null);
  const [qaBusy, setQaBusy] = useState(false);
  const [qaError, setQaError] = useState('');
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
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
  const busyRef = useRef(false);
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

  // Logout / dusra business login (audit Critical 2): session
  // yahan se chat saaf karta hai taaki purani chat/draft dusre
  // business ko kabhi na dikhe.
  useEffect(() => {
    registerHelpBotClear(() => {
      savedMessages = [];
      setMessages([]);
      setFailed(null);
      setPhoto(null);
      setInput('');
      setQaItems(null);
      setQaOpen(false);
    });
    return () => registerHelpBotClear(null);
  }, []);

  useEffect(() => {
    savedMessages = messages;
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
    (e: unknown): string => friendlyError(e, t, lang),
    [lang, t],
  );

  const patchMsg = useCallback((id: number, patch: Partial<ChatMsg>) => {
    setMessages((list) =>
      list.map((m) => (m.id === id ? { ...m, ...patch } : m)),
    );
  }, []);

  const addBotReply = useCallback((res: HelpBotReply) => {
    const reply = (res.reply ?? '').trim();
    setMessages((list) => [
      ...list,
      {
        id: newId(),
        role: 'bot',
        text: reply,
        draft: res.draft ?? undefined,
        draftState: res.draft ? 'pending' : undefined,
      },
    ]);
    if (res.draft) void playSound('approval');
  }, []);

  // Ek hi kaam ek samay par — double-tap par dusra request nahi.
  const runBusy = useCallback(
    async (work: () => Promise<void>, onFail: (msg: string) => void) => {
      if (busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      setFailed(null);
      try {
        await work();
      } catch (e) {
        const msg = errText(e);
        showToast(msg, 'error');
        onFail(msg);
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [errText, showToast],
  );

  const sendText = useCallback(
    (raw: string) => {
      const text = raw.trim();
      if (!text || busyRef.current) return;
      setMessages((list) => [...list, { id: newId(), role: 'owner', text }]);
      setInput('');
      void runBusy(
        async () => addBotReply(await api.helpBotMessage(text, lang)),
        (msg) =>
          setFailed({
            message: msg,
            retry: () => {
              void runBusy(
                async () => addBotReply(await api.helpBotMessage(text, lang)),
                (m2) => setFailed({ message: m2, retry: () => sendText(text) }),
              );
            },
          }),
      );
    },
    [addBotReply, lang, runBusy],
  );

  const sendPhoto = useCallback(() => {
    if (!photo || busyRef.current) return;
    const caption = input.trim();
    const sending = photo;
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
    setPhoto(null);
    setInput('');
    const attempt = () =>
      runBusy(
        async () =>
          addBotReply(
            sending.kind === 'pdf'
              ? await api.helpBotPdf(sending, caption, lang)
              : await api.helpBotPhoto(sending, caption, lang),
          ),
        (msg) => setFailed({ message: msg, retry: () => void attempt() }),
      );
    void attempt();
  }, [addBotReply, input, lang, photo, runBusy, t]);

  const onSend = () => {
    if (photo) sendPhoto();
    else sendText(input);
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
        if (typeof asset.fileSize === 'number' && asset.fileSize > 10 * 1024 * 1024) {
          showToast(t('audit.file_too_big'), 'error');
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
        showToast(t('audit.file_too_big'), 'error');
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
    try {
      const res = await api.helpBotTranscribe(file, lang);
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
      // Fail par asal wajah toast me, bar ka text jaisa tha waisa.
      showToast(errText(e), 'error');
    } finally {
      setTranscribing(false);
    }
  }, [errText, lang, recorder, showToast, t]);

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
    if (busyRef.current) return;
    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) {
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
      showToast(errText(e), 'error');
    }
  }, [errText, recorder, recording, showToast, stopAndTranscribe, t]);

  // App bhasha badle to purani bhasha ke Q&A na dikhen.
  useEffect(() => {
    setQaItems(null);
  }, [lang]);

  const loadQa = useCallback(async () => {
    if (qaBusy) return;
    setQaBusy(true);
    setQaError('');
    try {
      const res = await api.helpBotQa(lang);
      setQaItems(Array.isArray(res.items) ? res.items : []);
    } catch (e) {
      setQaError(errText(e));
    } finally {
      setQaBusy(false);
    }
  }, [errText, qaBusy, lang]);

  const toggleQa = () => {
    const next = !qaOpen;
    setQaOpen(next);
    if (next && qaItems === null && !qaBusy) void loadQa();
  };

  const askQa = (item: HelpBotQaItem) => {
    setQaOpen(false);
    setMessages((list) => [
      ...list,
      { id: newId(), role: 'owner', text: item.q },
      { id: newId(), role: 'bot', text: item.a },
    ]);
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

  const confirmDraft = (msg: ChatMsg) => {
    if (!msg.draft || msg.draftState !== 'pending' || busyRef.current) return;
    const draftId = msg.draft.id;
    patchMsg(msg.id, { draftState: 'confirming' });
    void runBusy(
      async () => {
        const res = await api.helpBotDraftConfirm(draftId, lang);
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
      () => patchMsg(msg.id, { draftState: 'pending' }),
    );
  };

  const rejectDraft = (msg: ChatMsg) => {
    if (msg.draftState !== 'pending' || busyRef.current) return;
    // Nahi = kuch apply nahi hua; draft yahin band, server par
    // koi change gaya hi nahi tha.
    patchMsg(msg.id, { draftState: 'rejected' });
    setMessages((list) => [
      ...list,
      { id: newId(), role: 'bot', text: t('help.rejected') },
    ]);
  };

  const undoChange = (msg: ChatMsg) => {
    if (msg.changeId === undefined || msg.draftState !== 'confirmed') return;
    if (busyRef.current) return;
    const changeId = msg.changeId;
    patchMsg(msg.id, { draftState: 'undoing' });
    void runBusy(
      async () => {
        const res = await api.helpBotChangeUndo(changeId, lang);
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
      () => patchMsg(msg.id, { draftState: 'confirmed' }),
    );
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
    setMessages([]);
    setFailed(null);
    setPhoto(null);
    setInput('');
  };

  const chips = [
    t('help.chip_price'),
    t('help.chip_closed'),
    t('help.chip_staff'),
    t('help.chip_reminder'),
  ];
  const empty = messages.length === 0;
  const sendDisabled =
    busy || recording || transcribing || (!photo && !input.trim());

  const renderDraft = (msg: ChatMsg) => {
    const draft = msg.draft;
    if (!draft) return null;
    const state = msg.draftState ?? 'pending';
    const done = state === 'confirmed' || state === 'undoing' || state === 'undone';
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
        {(draft.changes ?? []).map((change, i) => (
          <View key={i} style={styles.changeRow}>
            <Text style={styles.changeLabel}>{change.label}</Text>
            <View style={styles.changeValues}>
              <Text style={styles.changeOld}>
                {change.old === null || change.old === undefined || change.old === ''
                  ? '—'
                  : String(change.old)}
              </Text>
              <Ionicons name="arrow-forward" size={15} color={colors.faint} />
              <Text style={styles.changeNew}>
                {change.new === null || change.new === undefined || change.new === ''
                  ? '—'
                  : String(change.new)}
              </Text>
            </View>
          </View>
        ))}
        {(draft.removed_services ?? []).length ? (
          <View style={styles.changeRow}>
            <Text style={styles.changeLabel}>{t('audit.removed_services')}</Text>
            <Text style={styles.changeNew}>
              {(draft.removed_services ?? [])
                .map((r) => (typeof r === 'string' ? r : (r.name ?? '—')))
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
                <View style={styles.changeValues}>
                  <Text style={styles.changeOld}>
                    {change.old === null || change.old === undefined || change.old === ''
                      ? '—'
                      : String(change.old)}
                  </Text>
                  <Ionicons name="arrow-forward" size={15} color={colors.faint} />
                  <Text style={styles.changeNew}>
                    {change.new === null || change.new === undefined || change.new === ''
                      ? '—'
                      : String(change.new)}
                  </Text>
                </View>
              </View>
            ))
          : draft.profile_changes
            ? Object.entries(draft.profile_changes).map(([k, v]) => (
                <View key={`p-${k}`} style={styles.changeRow}>
                  <Text style={styles.changeLabel}>
                    {t('audit.profile_changes')}: {k}
                  </Text>
                  <Text style={styles.changeNew}>{String(v ?? '—')}</Text>
                </View>
              ))
            : null}
        {draft.audience_change ? (
          <View style={styles.changeRow}>
            <Text style={styles.changeLabel}>{t('audit.audience_change')}</Text>
            <Text style={styles.changeNew}>
              {typeof draft.audience_change === 'string'
                ? draft.audience_change
                : `${String(draft.audience_change.old ?? '—')} → ${String(draft.audience_change.new ?? '—')}`}
            </Text>
          </View>
        ) : null}
        {(draft.faqs ?? []).map((faq, i) => (
          <View key={`f${i}`} style={styles.changeRow}>
            <Text style={styles.changeLabel}>{faq.q ?? faq.question ?? 'FAQ'}</Text>
            <Text style={styles.changeNew}>
              {t('audit.faq_answer')}: {faq.answer ?? faq.a ?? '—'}
            </Text>
          </View>
        ))}
        {state === 'pending' || state === 'confirming' ? (
          <>
            <BoldText text={t('help.draft_note')} style={styles.draftNote} />
            <View style={styles.draftBtns}>
              <Pressable
                onPress={() => confirmDraft(msg)}
                disabled={state === 'confirming' || busy}
                accessibilityRole="button"
                accessibilityLabel={t('help.haan')}
                style={({ pressed }) => [styles.haanWrap, pressed && styles.pressed]}
              >
                <Gradient colors={GRADIENTS.primary} style={styles.haanBtn}>
                  {state === 'confirming' ? (
                    <ActivityIndicator color="#fff" size="small" />
                  ) : (
                    <Ionicons name="checkmark" size={18} color="#fff" />
                  )}
                  <Text style={styles.haanText}>
                    {state === 'confirming' ? t('help.busy') : t('help.haan')}
                  </Text>
                </Gradient>
              </Pressable>
              <Pressable
                onPress={() => rejectDraft(msg)}
                disabled={state === 'confirming' || busy}
                accessibilityRole="button"
                accessibilityLabel={t('help.nahi')}
                style={({ pressed }) => [styles.nahiBtn, pressed && styles.pressed]}
              >
                <Text style={styles.nahiText}>{t('help.nahi')}</Text>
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
                style={({ pressed }) => [styles.undoBtn, pressed && styles.pressed]}
              >
                {state === 'undoing' ? (
                  <ActivityIndicator color={colors.brandDeep} size="small" />
                ) : (
                  <Ionicons name="arrow-undo-outline" size={16} color={colors.brandDeep} />
                )}
                <Text style={styles.undoText}>
                  {state === 'undoing' ? t('help.busy') : t('help.undo')}
                </Text>
              </Pressable>
            ) : null}
          </View>
        )}
      </View>
    );
  };

  return (
    <KeyboardAvoidingView
      style={styles.root}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      {/* Chat header: bot naam + online dot + Q&A / nayi baat */}
      <View style={styles.chatHead}>
        <View>
          <HelpBotLogo size={42} variant="orb" />
          <View style={styles.onlineDot} />
        </View>
        <View style={styles.chatHeadMain}>
          <Text style={styles.botName}>{t('help.title')}</Text>
          <Text style={styles.onlineText}>{t('help.online')}</Text>
        </View>
        <Pressable
          onPress={toggleQa}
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
            size={17}
            color={qaOpen ? '#fff' : colors.brandDeep}
          />
          <Text style={[styles.qaBtnText, qaOpen && styles.qaBtnTextOn]}>
            {t('help.qa')}
          </Text>
        </Pressable>
        <Pressable
          onPress={newChat}
          accessibilityRole="button"
          accessibilityLabel={t('help.new_chat')}
          hitSlop={10}
          style={({ pressed }) => [styles.headIconBtn, pressed && styles.pressed]}
        >
          <Ionicons name="refresh-outline" size={19} color={colors.brandDeep} />
        </Pressable>
      </View>

      <ScrollView
        ref={(r: unknown) => {
          scrollRef.current = r as typeof scrollRef.current;
        }}
        style={styles.scroll}
        contentContainerStyle={styles.sheet}
        keyboardShouldPersistTaps="handled"
      >
        {/* Welcome hamesha pehla bot bubble */}
        <View style={styles.botRow}>
          <View style={styles.miniAvatarWrap}><HelpBotLogo size={26} variant="orb" /></View>
          <View style={styles.botBubble}>
            <BoldText text={t('help.welcome')} style={styles.botText} />
          </View>
        </View>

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
                  style={({ pressed }) => [styles.chip, pressed && styles.pressed]}
                >
                  <Text style={styles.chipText}>{chip}</Text>
                </Pressable>
              ))}
            </View>
          </View>
        ) : null}

        {messages.map((msg) =>
          msg.role === 'owner' ? (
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
          <View style={styles.botRow} accessibilityLabel={t('help.typing')}>
            <View style={styles.miniAvatarWrap}><HelpBotLogo size={26} variant="orb" /></View>
            <View style={[styles.botBubble, styles.typingBubble]}>
              <TypingDots />
              <Text style={styles.typingText}>{t('help.typing')}</Text>
            </View>
          </View>
        ) : null}
      </ScrollView>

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
            style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
          >
            <Text style={styles.retryText}>{t('help.retry')}</Text>
          </Pressable>
          <Pressable
            onPress={() => setFailed(null)}
            accessibilityRole="button"
            accessibilityLabel={t('common.close')}
            hitSlop={10}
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

      {/* Typing bar (Antigravity style, Prakash 28 Dec): ek bada
          rounded pill container, andar photo left, beech me badhta
          text, right side mic aur uske paas gol send/next. Sab ek
          hi bar ke andar, bikhre button nahi. Recording me bar ke
          andar hi timer + rokne ka button dikhta hai. */}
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
              disabled={busy || transcribing}
              accessibilityRole="button"
              accessibilityLabel={t('help.attach')}
              style={({ pressed }) => [
                styles.composerIconBtn,
                (busy || transcribing) && styles.composerBtnOff,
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
              editable={!busy}
              accessibilityLabel={t('help.input_ph')}
              style={styles.input}
            />
          )}
          <Pressable
            onPress={() => void toggleMic()}
            disabled={(busy || transcribing) && !recording}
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
        message={t('help.new_chat_confirm')}
        confirmLabel={t('help.new_chat_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={confirmNewChat}
        onCancel={() => setNewChatOpen(false)}
      />
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  pressed: { transform: [{ scale: 0.96 }], opacity: 0.9 },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  chatHead: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 16,
    paddingVertical: 10,
    backgroundColor: colors.surface,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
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
  qaBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    minHeight: touch.min,
    paddingHorizontal: 14,
    borderRadius: radius.chip,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  qaBtnOn: { backgroundColor: colors.brand, borderColor: colors.brand },
  qaBtnText: { fontFamily: fonts.bodyBold, fontSize: type.small, color: colors.brandDeep },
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
  chipsWrap: { marginLeft: 34, gap: 8 },
  chipsLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: type.caption,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: colors.muted,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: {
    minHeight: touch.min,
    justifyContent: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.chip,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  chipText: { fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.brandDeep },
  typingBubble: { flexDirection: 'row', alignItems: 'center', gap: 9 },
  typingRow: { flexDirection: 'row', gap: 4, alignItems: 'center' },
  typingDot: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.brand },
  typingText: { fontFamily: fonts.bodyMedium, fontSize: type.small, color: colors.muted },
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
  changeNew: { fontFamily: fonts.bodyBold, fontSize: type.body, color: colors.ok },
  draftNote: { fontFamily: fonts.body, fontSize: type.small, lineHeight: 19, color: colors.ink3 },
  draftBtns: { flexDirection: 'row', alignItems: 'center', gap: 10, flexWrap: 'wrap' },
  haanWrap: { flex: 1, minWidth: 150 },
  haanBtn: {
    minHeight: 50,
    borderRadius: radius.md,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    paddingHorizontal: 16,
  },
  haanText: { fontFamily: fonts.bodyBold, fontSize: type.title, color: '#fff' },
  nahiBtn: {
    minHeight: 50,
    minWidth: 92,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 16,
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
    gap: 14,
    minHeight: 68,
    paddingVertical: 10,
    paddingHorizontal: 8,
    borderRadius: 16,
  },
  sheetRowPressed: { backgroundColor: colors.surface2 },
  sheetIconTile: {
    width: 48,
    height: 48,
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
    marginTop: 10,
    minHeight: 50,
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
