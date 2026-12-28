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
import * as ImagePicker from 'expo-image-picker';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Animated,
  Image,
  KeyboardAvoidingView,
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
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { HelpBotLogo } from '../../components/HelpBotLogo';
import { useToast } from '../../components/Toast';
import { useI18n } from '../../i18n';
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
  const [messages, setMessages] = useState<ChatMsg[]>(savedMessages);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [photo, setPhoto] = useState<PendingPhoto | null>(null);
  const [qaOpen, setQaOpen] = useState(false);
  const [qaItems, setQaItems] = useState<HelpBotQaItem[] | null>(null);
  const [qaBusy, setQaBusy] = useState(false);
  const [qaError, setQaError] = useState('');
  const [recording, setRecording] = useState(false);
  const [recordSecs, setRecordSecs] = useState(0);
  const [failed, setFailed] = useState<{
    message: string;
    retry: () => void;
  } | null>(null);
  const scrollRef = useRef<{ scrollToEnd: (o?: { animated?: boolean }) => void } | null>(null);
  const busyRef = useRef(false);
  const recordTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const recordStartedAt = useRef(0);
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);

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
      if (recorder.isRecording) void recorder.stop().catch(() => undefined);
    },
    [recorder],
  );

  const errText = useCallback(
    (e: unknown): string => {
      // Asal wajah dikhao — backend ka message hu-bahu, net fail
      // ho to wo bhi saaf. Jhootha "ho gaya" kabhi nahi.
      if (e instanceof ApiError) return e.message;
      return e instanceof Error ? e.message : t('common.something_wrong');
    },
    [t],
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
        text: caption || t('help.photo_msg'),
        photoUri: sending.uri,
      },
    ]);
    setPhoto(null);
    setInput('');
    const attempt = () =>
      runBusy(
        async () =>
          addBotReply(await api.helpBotPhoto(sending, caption, lang)),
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
        const ext =
          mime === 'image/png' ? 'png' : mime === 'image/webp' ? 'webp' : 'jpg';
        setPhoto({
          uri: asset.uri,
          name: asset.fileName ?? `help-photo.${ext}`,
          mimeType: mime,
        });
      } catch (e) {
        showToast(errText(e), 'error');
      }
    },
    [errText, showToast, t],
  );

  const askPhotoSource = () => {
    Alert.alert(t('help.photo'), t('help.photo_note').replaceAll('**', ''), [
      { text: t('help.camera'), onPress: () => void pickPhoto(true) },
      { text: t('help.gallery'), onPress: () => void pickPhoto(false) },
      { text: t('common.confirm_no'), style: 'cancel' },
    ]);
  };

  const stopAndSendVoice = useCallback(async () => {
    if (recordTimer.current) clearInterval(recordTimer.current);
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
    const ownerId = newId();
    setMessages((list) => [
      ...list,
      { id: ownerId, role: 'owner', text: t('help.voice_msg') },
    ]);
    const attempt = () =>
      runBusy(
        async () => {
          const res = await api.helpBotVoice(file, lang);
          // Backend ne jo suna wahi owner bubble me dikhe.
          if (res.transcript?.trim()) {
            patchMsg(ownerId, { text: res.transcript.trim() });
          }
          addBotReply(res);
        },
        (msg) => setFailed({ message: msg, retry: () => void attempt() }),
      );
    void attempt();
  }, [addBotReply, errText, lang, patchMsg, recorder, runBusy, showToast, t]);

  const toggleMic = useCallback(async () => {
    if (recording) {
      void stopAndSendVoice();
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
      setRecordSecs(0);
      setRecording(true);
      recordTimer.current = setInterval(
        () =>
          setRecordSecs(
            Math.floor((Date.now() - recordStartedAt.current) / 1000),
          ),
        500,
      );
    } catch (e) {
      showToast(errText(e), 'error');
    }
  }, [errText, recorder, recording, showToast, stopAndSendVoice, t]);

  const loadQa = useCallback(async () => {
    if (qaBusy) return;
    setQaBusy(true);
    setQaError('');
    try {
      const res = await api.helpBotQa();
      setQaItems(Array.isArray(res.items) ? res.items : []);
    } catch (e) {
      setQaError(errText(e));
    } finally {
      setQaBusy(false);
    }
  }, [errText, qaBusy]);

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

  const confirmDraft = (msg: ChatMsg) => {
    if (!msg.draft || msg.draftState !== 'pending' || busyRef.current) return;
    const draftId = msg.draft.id;
    patchMsg(msg.id, { draftState: 'confirming' });
    void runBusy(
      async () => {
        const res = await api.helpBotDraftConfirm(draftId);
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
        const res = await api.helpBotChangeUndo(changeId);
        patchMsg(msg.id, { draftState: 'undone', canUndo: false });
        setMessages((list) => [
          ...list,
          {
            id: newId(),
            role: 'bot',
            text: (res.reply ?? '').trim() || t('help.undone'),
          },
        ]);
        showToast(t('help.undone'), 'success');
      },
      () => patchMsg(msg.id, { draftState: 'confirmed' }),
    );
  };

  const newChat = () => {
    if (busyRef.current || recording) return;
    Alert.alert(t('help.new_chat'), t('help.new_chat_confirm'), [
      { text: t('common.confirm_no'), style: 'cancel' },
      {
        text: t('help.haan'),
        onPress: () => {
          setMessages([]);
          setFailed(null);
          setPhoto(null);
          setInput('');
        },
      },
    ]);
  };

  const chips = [
    t('help.chip_price'),
    t('help.chip_closed'),
    t('help.chip_staff'),
    t('help.chip_reminder'),
  ];
  const empty = messages.length === 0;
  const sendDisabled = busy || recording || (!photo && !input.trim());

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
          hitSlop={6}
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
            hitSlop={8}
          >
            <Ionicons name="close" size={18} color={colors.muted} />
          </Pressable>
        </View>
      ) : null}

      {/* Photo preview + honest caption note */}
      {photo ? (
        <View style={styles.photoBar}>
          <Image
            source={{ uri: photo.uri }}
            style={styles.photoThumb}
            resizeMode="cover"
            accessibilityLabel={t('help.photo_msg')}
          />
          <View style={styles.photoMain}>
            <BoldText text={t('help.photo_note')} style={styles.photoNote} />
          </View>
          <Pressable
            onPress={() => setPhoto(null)}
            accessibilityRole="button"
            accessibilityLabel={t('help.photo_remove')}
            hitSlop={8}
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
          <Pressable
            onPress={askPhotoSource}
            disabled={busy || recording}
            accessibilityRole="button"
            accessibilityLabel={t('help.photo')}
            style={({ pressed }) => [
              styles.composerIconBtn,
              (busy || recording) && styles.composerBtnOff,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons name="image-outline" size={21} color={colors.brandDeep} />
          </Pressable>
          {recording ? (
            <View style={styles.recordingBox} accessibilityRole="text">
              <View style={styles.recordingDot} />
              <Text style={styles.recordingText}>
                {t('help.recording')} · {recordSecs}s
              </Text>
            </View>
          ) : (
            <TextInput
              value={input}
              onChangeText={setInput}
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
            disabled={busy && !recording}
            accessibilityRole="button"
            accessibilityLabel={recording ? t('help.mic_stop') : t('help.mic')}
            accessibilityState={{ selected: recording }}
            style={({ pressed }) => [
              styles.composerIconBtn,
              recording && styles.micRecording,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons
              name={recording ? 'stop' : 'mic-outline'}
              size={21}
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
                sendDisabled && styles.sendDisabled,
                pressed && styles.pressed,
              ]}
            >
              <Gradient colors={GRADIENTS.primary} style={styles.sendBtn}>
                {busy ? (
                  <ActivityIndicator color="#fff" size="small" />
                ) : (
                  <Ionicons name="arrow-up" size={20} color="#fff" />
                )}
              </Gradient>
            </Pressable>
          ) : null}
        </View>
      </View>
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
    width: 42,
    height: 42,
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
    minHeight: 38,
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
  photoMain: { flex: 1 },
  photoNote: { fontFamily: fonts.body, fontSize: type.caption, lineHeight: 17, color: colors.ink3 },
  photoRemove: {
    width: 36,
    height: 36,
    borderRadius: 18,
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
  // Ek bada rounded typing bar — halki border, naram shadow,
  // andar photo/text/mic/send sab ek line me (text badhne par
  // bar uncha hota hai, button neeche chipke rehte hain).
  composer: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 4,
    backgroundColor: '#fff',
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 28,
    padding: 6,
    shadowColor: '#0F2D5A',
    shadowOpacity: 0.08,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
    elevation: 2,
  },
  composerRecording: { borderColor: '#F5C6C6', backgroundColor: '#FFF9F9' },
  composerIconBtn: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
  composerBtnOff: { opacity: 0.35 },
  micRecording: { backgroundColor: colors.badSolid },
  recordingBox: {
    flex: 1,
    minHeight: 42,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    paddingHorizontal: 8,
  },
  recordingDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.badSolid },
  recordingText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.bad },
  input: {
    flex: 1,
    minHeight: 42,
    maxHeight: 120,
    paddingHorizontal: 8,
    paddingTop: Platform.OS === 'ios' ? 11 : 9,
    paddingBottom: Platform.OS === 'ios' ? 11 : 9,
    fontFamily: fonts.body,
    fontSize: type.body,
    color: colors.ink2,
  },
  sendWrap: { borderRadius: 21 },
  sendDisabled: { opacity: 0.35 },
  sendBtn: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
