// Test Chat — web chat.html hu-bahu: test chips, chat bubbles
// (user neela daahine, bot safed baayein), typing dots, Send,
// Chat saaf karo, fail hue message, delivery haalat, note.
// Shabd web i18n.py se, bubble rang dashboard.css .tc-msg se.
//
// Prakash ki shikayat (27 Dec): Today strip ka "resend" redirect
// samajh nahi aaya tha. Isliye fail hue message screen ke UPAR
// saaf card me hain — banner ("asal customer ke message hain —
// test nahi"), har fail message ki line, aur bada saaf button
// "Resend failed messages". Resend ke baad asal result wahi
// card me dikhta hai (kitne gaye, kitne ab bhi fail) — success
// tick sirf tab jab asal me sab chale gaye hon.
//
// Data: GET /test-chat {messages, failed, failed_count, delivery?}
//       POST /test-chat/send {message} -> {reply, conversation_id?}
//       POST /test-chat/resend-failed {} -> {resent, failed}
// Field naam defensive padhe jate hain (list coordinator report me).
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  Easing,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiRequest } from '../../api/client';
import { useActionError } from '../../components/ActionUi';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  Badge,
  ErrorCard,
  FxSlide,
  LoadingCard,
  PageTitle,
  relTime,
  SectionHead,
  type BadgeKind,
} from '../../components/DataUi';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { AiPulseDot } from '../../components/fx';
import { normBizType, useI18n, type Lang } from '../../i18n';
import { useKeyboardPad } from '../../keyboardPad';
import { useSession } from '../../auth/session';
import { colors, fonts, radius } from '../../theme';

type Dict = Record<Lang, string>;
const L = {
  title: { hinglish: 'Test Chat (WhatsApp ke bina)', english: 'Test Chat (without WhatsApp)', hindi: 'टेस्ट चैट (WhatsApp के बिना)' },
  sub: { hinglish: 'AI employee ko khud parakho — yeh test chat hai, asal customer ki chat nahi', english: "Test the AI employee yourself — this is a test chat, not a real customer's chat", hindi: 'AI कर्मचारी को ख़ुद परखें — यह टेस्ट चैट है, असली ग्राहक की चैट नहीं' },
  chipPrice: { hinglish: 'Keratin ka price pucho', english: 'Ask Keratin price', hindi: 'Keratin की कीमत पूछो' },
  chipBook: { hinglish: 'Kal booking karo', english: 'Book for tomorrow', hindi: 'कल बुकिंग करो' },
  chipDiscount: { hinglish: 'Discount mango', english: 'Ask for a discount', hindi: 'डिस्काउंट मांगो' },
  chipClosed: { hinglish: 'Band din par pucho', english: 'Ask about a closed day', hindi: 'बंद दिन पर पूछो' },
  welcome: { hinglish: 'Agent test karne ke liye neeche message likhein.', english: 'Write a message below to test the agent.', hindi: 'एजेंट परखने के लिए नीचे संदेश लिखें।' },
  inputPh: { hinglish: 'Kal shaam ko haircut ka slot hai?', english: 'Is there a haircut slot tomorrow evening?', hindi: 'कल शाम को हेयरकट का स्लॉट है?' },
  inputLabel: { hinglish: 'Test message', english: 'Test message', hindi: 'टेस्ट संदेश' },
  send: { hinglish: 'Send', english: 'Send', hindi: 'भेजें' },
  sending: { hinglish: 'Bhej rahe hain…', english: 'Sending…', hindi: 'भेजा जा रहा है…' },
  typing: { hinglish: 'AI soch raha hai…', english: 'AI is thinking…', hindi: 'AI सोच रहा है…' },
  clear: { hinglish: 'Chat saaf karo', english: 'Clear chat', hindi: 'चैट साफ़ करें' },
  clearConfirm: { hinglish: 'Test chat saaf karein?', english: 'Clear the test chat?', hindi: 'टेस्ट चैट साफ़ करें?' },
  goHome: { hinglish: 'Home par jao', english: 'Go home', hindi: 'होम पर जाएँ' },
  sendFailed: { hinglish: 'Message nahi gaya — ek baar dobara bhejo.', english: 'The message did not go through — please send it again.', hindi: 'संदेश नहीं गया — एक बार फिर भेजें।' },
  retry: { hinglish: 'Dobara bhejo', english: 'Retry', hindi: 'फिर भेजें' },
  failedTitle: { hinglish: 'Fail hue message', english: 'Failed messages', hindi: 'नाकाम संदेश' },
  failedCount: { hinglish: '{n} fail', english: '{n} failed', hindi: '{n} नहीं गए' },
  failedBannerPre: { hinglish: 'Neeche wale ', english: 'The messages below are from ', hindi: 'नीचे वाले ' },
  failedBannerBold: { hinglish: 'asal customer ke message hain — test nahi', english: 'real customers — not tests', hindi: 'असल ग्राहक के मैसेज हैं — टेस्ट नहीं' },
  failedBannerPost: { hinglish: '. Fail hue message dobara bhejo.', english: '. Resend the failed ones.', hindi: '। फेल हुए मैसेज दोबारा भेजें।' },
  failedBadge: { hinglish: 'Fail — customer ko nahi gaya', english: 'Failed — not sent to the customer', hindi: 'नाकाम — ग्राहक तक नहीं गया' },
  noFailed: { hinglish: 'Koi fail hua message nahi hai.', english: 'No failed messages.', hindi: 'कोई नाकाम मैसेज नहीं है।' },
  resendAll: { hinglish: 'Fail hue message dobara bhejo', english: 'Resend failed messages', hindi: 'नाकाम संदेश फिर भेजें' },
  resending: { hinglish: 'Dobara bhej rahe hain…', english: 'Resending…', hindi: 'फिर भेजा जा रहा है…' },
  resentOk: { hinglish: '{n} message dobara bhej diye gaye.', english: '{n} message(s) resent.', hindi: '{n} संदेश फिर भेज दिए गए।' },
  resentPartial: { hinglish: '{sent} bhej diye gaye, {left} ab bhi fail hain — neeche list me dekho.', english: '{sent} resent, {left} still failed — see the list below.', hindi: '{sent} भेज दिए गए, {left} अब भी नाकाम हैं — नीचे सूची देखें।' },
  resentNone: { hinglish: 'Ek bhi message nahi gaya — {left} ab bhi fail hain. Thodi der baad dobara try karo.', english: 'No message went through — {left} still failed. Please try again in a bit.', hindi: 'एक भी संदेश नहीं गया — {left} अब भी नाकाम हैं। थोड़ी देर बाद फिर कोशिश करें।' },
  deliveryTitle: { hinglish: 'Bheje gaye message ki haalat', english: 'Status of sent messages', hindi: 'भेजे गए मैसेज की हालत' },
  deliveryCount: { hinglish: 'aakhri {n}', english: 'latest {n}', hindi: 'आखिरी {n}' },
  deliverySub: { hinglish: 'Asal customer ko gaye aakhri message — bheja, pahuncha, padha ya fail.', english: 'The latest messages to real customers — sent, delivered, read or failed.', hindi: 'असल ग्राहक को गए आखिरी मैसेज — भेजा, पहुँचा, पढ़ा या नाकाम।' },
  deliveryEmpty: { hinglish: 'Abhi asal customer ko koi message nahi gaya hai.', english: 'No message has gone to a real customer yet.', hindi: 'अभी असल ग्राहक को कोई मैसेज नहीं गया है।' },
  notePre: { hinglish: 'Yahan ke jawab ', english: 'Replies here come from the ', hindi: 'यहाँ के जवाब ' },
  noteBold1: { hinglish: 'asal AI employee', english: 'real AI employee', hindi: 'असली AI कर्मचारी' },
  noteMid: { hinglish: ' ke hi hote hain — ', english: ' — from the ', hindi: ' के ही होते हैं — ' },
  noteBold2: { hinglish: 'price table aur documents', english: 'price table and your documents', hindi: 'कीमत टेबल और दस्तावेज़ों' },
  notePost: { hinglish: ' se. Ye test chat hai, asal customer ki chat nahi.', english: '. This is a test chat, not a real customer conversation.', hindi: ' से। यह टेस्ट चैट है, असली ग्राहक की बातचीत नहीं।' },
} satisfies Record<string, Dict>;

function tr(lang: Lang, d: Dict, vars?: Record<string, string>): string {
  let s = d[lang] ?? d.english;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  return s;
}

// Test chips category ke hisaab se (audit medium) — kirana ko
// Keratin nahi dikhega.
const CHIP_SETS: Record<string, { label: Dict; message: string }[]> = {
  salon: [
    { label: L.chipPrice, message: 'Keratin ka price kya hai?' },
    { label: L.chipBook, message: 'Kal 1:30 baje Keratin booking kar do' },
    { label: L.chipDiscount, message: 'Keratin 1900 me kar do, discount chahiye' },
    { label: L.chipClosed, message: 'Sunday ko booking ho sakti hai?' },
  ],
  kirana: [
    { label: { hinglish: 'Atta ka price pucho', english: 'Ask atta price', hindi: 'आटे की कीमत पूछो' }, message: 'Atta ka price kya hai?' },
    { label: { hinglish: 'Order karo', english: 'Place an order', hindi: 'ऑर्डर करो' }, message: 'Kal 5 kg atta aur 1 litre tel bhej do' },
    { label: L.chipDiscount, message: 'Atta par discount chahiye' },
    { label: L.chipClosed, message: 'Sunday ko order ho sakta hai?' },
  ],
  clinic: [
    { label: { hinglish: 'Checkup ka price pucho', english: 'Ask checkup price', hindi: 'जाँच की कीमत पूछो' }, message: 'Checkup ka price kya hai?' },
    { label: { hinglish: 'Kal appointment karo', english: 'Book appointment tomorrow', hindi: 'कल अपॉइंटमेंट करो' }, message: 'Kal 11 baje appointment kar do' },
    { label: L.chipDiscount, message: 'Checkup par discount chahiye' },
    { label: L.chipClosed, message: 'Sunday ko appointment ho sakta hai?' },
  ],
  coaching: [
    { label: { hinglish: 'Course fees pucho', english: 'Ask course fees', hindi: 'कोर्स फीस पूछो' }, message: 'Maths course ki fees kya hai?' },
    { label: { hinglish: 'Admission pucho', english: 'Ask about admission', hindi: 'दाख़िला पूछो' }, message: 'Admission kab se shuru hai?' },
    { label: L.chipDiscount, message: 'Fees par discount chahiye' },
    { label: L.chipClosed, message: 'Sunday ko class hoti hai?' },
  ],
};

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {};
const arr = (v: unknown): Obj[] =>
  Array.isArray(v) ? (v.filter((x) => x && typeof x === 'object') as Obj[]) : [];
function pick(o: Obj, keys: string[]): unknown {
  for (const k of keys) if (o[k] !== undefined && o[k] !== null) return o[k];
  return undefined;
}
const num = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isFinite(v) ? v : undefined;
const str = (v: unknown): string | undefined =>
  typeof v === 'string' && v.trim() !== '' ? v : typeof v === 'number' ? String(v) : undefined;

interface ChatMsg {
  key: string;
  role: 'user' | 'bot' | 'fail';
  text: string;
  retryText?: string;
}
interface FailedMsg {
  key: string;
  name: string;
  body: string;
  when?: string;
  error?: string;
}
interface DeliveryMsg {
  key: string;
  name: string;
  body: string;
  when?: string;
  statusLabel: string;
  badge: BadgeKind;
  ticks?: string;
}

function parseServerMessages(rows: Obj[]): ChatMsg[] {
  return rows.flatMap((m, i) => {
    const roleRaw = str(pick(m, ['role', 'sender', 'from', 'direction', 'type']))?.toLowerCase();
    const text = str(pick(m, ['text', 'body', 'message', 'content', 'reply']));
    if (!text) return [];
    const isUser =
      roleRaw === 'user' || roleRaw === 'customer' || roleRaw === 'inbound' || roleRaw === 'in';
    return [{ key: `${str(m.id) ?? 'srv'}-${i}`, role: isUser ? ('user' as const) : ('bot' as const), text }];
  });
}

/** Web TC-8: bot ke *shabd* bold, baaki seedha text. */
function BotText({ text }: { text: string }) {
  const parts = text.split(/\*(.+?)\*/g);
  return (
    <Text style={styles.botText}>
      {parts.map((p, i) =>
        i % 2 === 1 ? (
          <Text key={i} style={styles.bold}>
            {p}
          </Text>
        ) : (
          p
        ),
      )}
    </Text>
  );
}

/** Typing ke teen bindu ek-ek karke uthte hain. */
function TypingDots() {
  const v = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.timing(v, {
        toValue: 1,
        duration: 900,
        easing: Easing.inOut(Easing.ease),
        useNativeDriver: true,
      }),
    );
    loop.start();
    return () => loop.stop();
  }, [v]);
  return (
    <View style={styles.dots}>
      {[0, 1, 2].map((i) => (
        <Animated.View
          key={i}
          style={[
            styles.dot,
            {
              opacity: v.interpolate({
                inputRange: [0, 0.33, 0.66, 1],
                outputRange:
                  i === 0 ? [1, 0.3, 0.3, 1] : i === 1 ? [0.3, 1, 0.3, 0.3] : [0.3, 0.3, 1, 0.3],
              }),
              transform: [
                {
                  translateY: v.interpolate({
                    inputRange: [0, 0.33, 0.66, 1],
                    outputRange:
                      i === 0 ? [-3, 0, 0, -3] : i === 1 ? [0, -3, 0, 0] : [0, 0, -3, 0],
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


/** NoteLine jaisa, lekin important shabd bold (web <b> wala niyam). */
function BoldNote({ children }: { children: React.ReactNode }) {
  return (
    <View style={styles.boldNote}>
      <Ionicons name="information-circle-outline" size={18} color={colors.muted} />
      <Text style={styles.boldNoteText}>{children}</Text>
    </View>
  );
}

export function TestChatScreen({
  onGoHome,
}: {
  /** "Home par jao" — coordinator wiring karega; na ho to button nahi dikhega. */
  onGoHome?: () => void;
}) {
  const { lang, t } = useI18n();
  const { state } = useSession();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [input, setInput] = useState('');
  const [msgs, setMsgs] = useState<ChatMsg[]>([]);
  const [sending, setSending] = useState(false);
  const [resendState, setResendState] = useState<FxButtonState>('idle');
  const [resendResult, setResendResult] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const convId = useRef<string | number | null>(null);
  const seeded = useRef(false);
  const sendingRef = useRef(false);
  const resendingRef = useRef(false);
  // RN 0.88 ke ref type alag hain — sirf kaam ke method rakhe hain.
  const scrollRef = useRef<{ scrollToEnd: (o?: { animated?: boolean }) => void } | null>(null);
  // Keyboard khule to input row uske upar rahe (Help Bot wala
  // 30 Dec bug yahan bhi tha: Android par behavior undefined).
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
  const inputRef = useRef<{ focus: () => void } | null>(null);

  const q = useQuery({
    queryKey: ['more', 'test-chat'],
    queryFn: () => apiRequest<Obj>('/test-chat'),
  });
  const biz = state.status === 'signedIn' ? state.business : null;
  const bizType = normBizType(
    (q.data as Obj | undefined)?.business_type ?? biz?.business_type ?? biz?.type,
  );
  const chips = CHIP_SETS[bizType] ?? CHIP_SETS.salon;

  const { failed, failedCount, delivery, hasDelivery } = useMemo(() => {
    const root = obj(q.data);
    const failedRows = arr(pick(root, ['failed', 'failed_messages', 'failures']));
    const failedList: FailedMsg[] = failedRows.map((fm, i) => {
      const created = str(pick(fm, ['created_at', 'at', 'timestamp']));
      return {
        key: `${str(fm.id) ?? 'fail'}-${i}`,
        name:
          str(pick(fm, ['customer_name', 'name', 'to', 'customer', 'phone_masked'])) ?? '—',
        body: str(pick(fm, ['body', 'text', 'message'])) ?? '',
        when:
          str(pick(fm, ['when', 'when_label'])) ??
          (created && !Number.isNaN(new Date(created).getTime())
            ? relTime(created, t)
            : created),
        error: str(pick(fm, ['error', 'error_message', 'reason'])),
      };
    });
    const deliveryRaw = pick(root, ['delivery', 'delivery_messages', 'deliveries', 'recent']);
    const deliveryList: DeliveryMsg[] = arr(deliveryRaw).map((dm, i) => {
      const status = str(pick(dm, ['status', 'state']))?.toLowerCase() ?? '';
      const created = str(pick(dm, ['created_at', 'at', 'timestamp']));
      return {
        key: `${str(dm.id) ?? 'del'}-${i}`,
        name: str(pick(dm, ['customer_name', 'name', 'to', 'customer'])) ?? '—',
        body: str(pick(dm, ['body', 'text', 'message'])) ?? '',
        when:
          str(pick(dm, ['when', 'when_label'])) ??
          (created && !Number.isNaN(new Date(created).getTime())
            ? relTime(created, t)
            : created),
        statusLabel: ['sent', 'delivered', 'read', 'failed', 'fail', 'queued', 'pending'].includes(status)
          ? status
          : '—',
        badge:
          status === 'failed' || status === 'fail'
            ? 'bad'
            : status === 'read' || status === 'delivered'
              ? 'ok'
              : 'info',
        ticks: str(dm.ticks),
      };
    });
    return {
      failed: failedList,
      failedCount:
        num(pick(root, ['failed_count', 'failed_total'])) ?? failedList.length,
      delivery: deliveryList,
      hasDelivery: deliveryRaw !== undefined,
    };
  }, [q.data, t]);

  // Server par purani test-chat history ho to pehli baar wahi se
  // shuru; na ho to web wala welcome. Baad ke refetch local chat
  // ko nahi mitayenge (fail/delivery hi taaza honge).
  useEffect(() => {
    if (seeded.current || !q.data) return;
    seeded.current = true;
    const root = obj(q.data);
    const cid = pick(root, ['conversation_id', 'conv_id']);
    if (typeof cid === 'string' || typeof cid === 'number') convId.current = cid;
    const server = parseServerMessages(arr(pick(root, ['messages', 'history', 'chat'])));
    setMsgs(
      server.length
        ? server
        : [{ key: 'welcome', role: 'bot', text: tr(lang, L.welcome) }],
    );
  }, [q.data, lang]);

  const scrollEnd = () =>
    requestAnimationFrame(() => scrollRef.current?.scrollToEnd({ animated: true }));

  async function send(raw?: string) {
    const message = (raw ?? input).trim();
    if (!message || sendingRef.current) return; // double-tap lock
    sendingRef.current = true;
    setSending(true);
    setInput('');
    setMsgs((m) => [
      ...m.filter((x) => x.role !== 'fail'),
      { key: `u-${Date.now()}`, role: 'user', text: message },
    ]);
    scrollEnd();
    try {
      const body: Obj = { message };
      if (convId.current !== null) body.conversation_id = convId.current;
      const res = obj(
        await apiRequest<Obj>('/test-chat/send', { method: 'POST', body }),
      );
      const cid = pick(res, ['conversation_id', 'conv_id']);
      if (typeof cid === 'string' || typeof cid === 'number') convId.current = cid;
      const reply =
        str(pick(res, ['reply', 'response', 'bot_reply', 'answer', 'text', 'message'])) ??
        parseServerMessages(arr(res.messages)).find((m) => m.role === 'bot')?.text;
      if (!reply) throw new Error('empty reply');
      setMsgs((m) => [...m, { key: `b-${Date.now()}`, role: 'bot', text: reply }]);
    } catch {
      // Web jaisa: fail bubble + Dobara bhejo, likha message wapas input me.
      setMsgs((m) => [
        ...m,
        { key: `f-${Date.now()}`, role: 'fail', text: tr(lang, L.sendFailed), retryText: message },
      ]);
      setInput(message);
    } finally {
      sendingRef.current = false;
      setSending(false);
      scrollEnd();
    }
  }

  async function resendFailed() {
    if (resendingRef.current) return; // double-tap lock
    resendingRef.current = true;
    setResendState('busy');
    setResendResult(null);
    try {
      const res = obj(
        await apiRequest<Obj>('/test-chat/resend-failed', { method: 'POST', body: {} }),
      );
      const resent = num(pick(res, ['resent', 'sent', 'resent_count', 'success'])) ?? null;
      const leftRaw = num(pick(res, ['failed', 'failed_count', 'remaining', 'still_failed']));
      const left =
        leftRaw !== undefined
          ? leftRaw
          : resent === null
            ? null
            : Math.max(0, failedCount - resent);
      // Asal result wahi card me — success tick sirf sab jaane par.
      if (resent === null || left === null) {
        setResendState('idle');
        setResendResult(t('audit.unknown'));
      } else if (resent > 0 && left === 0) {
        setResendState('success');
        setResendResult(tr(lang, L.resentOk, { n: String(resent) }));
        showToast(tr(lang, L.resentOk, { n: String(resent) }), 'pop');
      } else if (resent > 0) {
        setResendState('idle');
        setResendResult(
          tr(lang, L.resentPartial, { sent: String(resent), left: String(left) }),
        );
      } else {
        setResendState('idle');
        setResendResult(tr(lang, L.resentNone, { left: String(left) }));
      }
      await q.refetch();
      void qc.invalidateQueries({ queryKey: ['home'] });
      void qc.invalidateQueries({ queryKey: ['notifications'] });
      setTimeout(() => setResendState('idle'), 1600);
    } catch (e) {
      setResendState('idle');
      showToast(actionError(e), 'error');
    } finally {
      resendingRef.current = false;
    }
  }

  function clearChat() {
    setConfirmClear(true);
  }

  async function doClearChat() {
    setConfirmClear(false);
    // Server se bhi saaf karne ki koshish (audit 24). Endpoint na
    // ho (404) to sirf screen saaf hogi aur shabd wahi sach
    // bolta hai — jhootha "clear ho gaya" nahi.
    let serverCleared = false;
    try {
      await apiRequest('/test-chat/clear', { method: 'POST', body: {} });
      serverCleared = true;
    } catch {
      serverCleared = false;
    }
    convId.current = null;
    seeded.current = true;
    setMsgs([{ key: `welcome-${Date.now()}`, role: 'bot', text: tr(lang, L.welcome) }]);
    if (serverCleared) {
      void qc.invalidateQueries({ queryKey: ['more', 'test-chat'] });
    } else {
      showToast(t('audit.clear_screen_note'));
    }
  }

  return (
    <View
      ref={kbRootRef}
      onLayout={onKbRootLayout}
      style={[styles.root, { paddingBottom: kbPad }]}
    >
      <ScrollView
        ref={(r: unknown) => {
          scrollRef.current = r as typeof scrollRef.current;
        }}
        style={styles.root}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl
            refreshing={q.isRefetching}
            onRefresh={() => void q.refetch()}
            colors={[colors.brand]}
            tintColor={colors.brand}
          />
        }
      >
        <PageTitle title={tr(lang, L.title)} sub={tr(lang, L.sub)} />
        {q.data && q.isError ? (
          <Text style={styles.noFailed} accessibilityRole="alert">
            {t('audit.offline')}
          </Text>
        ) : null}

        {!q.data && q.isPending ? <LoadingCard /> : null}
        {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

        {q.data ? (
          <>
            {/* FAIL HUE MESSAGE — sabse upar, saaf card (Prakash ki
                shikayat ka jawab: yahi se dobara bhejna hai). */}
            <FxSlide index={0}>
              <View style={[styles.failedCard, failedCount > 0 && styles.failedCardWarn]}>
                <View style={styles.failedHead}>
                  <View style={styles.failedIcon}>
                    <Ionicons
                      name={failedCount > 0 ? 'alert-circle' : 'checkmark-circle'}
                      size={20}
                      color={failedCount > 0 ? '#DC2626' : '#15803D'}
                    />
                  </View>
                  <Text style={styles.failedTitle}>{tr(lang, L.failedTitle)}</Text>
                  <Text style={styles.failedCountText}>
                    {tr(lang, L.failedCount, { n: String(failedCount) })}
                  </Text>
                </View>

                {failedCount > 0 ? (
                  <>
                    <Text style={styles.failedBanner}>
                      {tr(lang, L.failedBannerPre)}
                      <Text style={styles.bold}>{tr(lang, L.failedBannerBold)}</Text>
                      {tr(lang, L.failedBannerPost)}
                    </Text>
                    {failed.map((fm, i) => (
                      <View
                        key={fm.key}
                        style={[styles.failRow, i < failed.length - 1 && styles.rowBorder]}
                      >
                        <View style={styles.rowMain}>
                          <Text style={styles.rowTitle}>{fm.name}</Text>
                          <Text style={styles.rowBody} numberOfLines={2}>
                            {fm.body}
                            {fm.when ? ` · ${fm.when}` : ''}
                          </Text>
                          {fm.error ? (
                            <Text style={styles.failError} numberOfLines={2}>
                              {fm.error}
                            </Text>
                          ) : null}
                        </View>
                        <Badge kind="bad" label={tr(lang, L.failedBadge)} />
                      </View>
                    ))}
                    <FxButton
                      variant="confirm"
                      state={resendState}
                      onPress={() => void resendFailed()}
                      accessibilityLabel={tr(lang, L.resendAll)}
                      style={styles.resendBtn}
                      background={<Gradient colors={GRADIENTS.primary} style={styles.btnBg} />}
                      busyContent={
                        <>
                          <Ionicons name="send-outline" size={17} color="#fff" />
                          <Text style={styles.resendText}>{tr(lang, L.resending)}</Text>
                        </>
                      }
                      successContent={
                        <>
                          <Ionicons name="checkmark" size={18} color="#15803D" />
                          <Text style={styles.resendSuccessText}>{tr(lang, L.resendAll)}</Text>
                        </>
                      }
                    >
                      <Ionicons name="send-outline" size={17} color="#fff" />
                      <Text style={styles.resendText}>{tr(lang, L.resendAll)}</Text>
                    </FxButton>
                  </>
                ) : (
                  <Text style={styles.noFailed}>{tr(lang, L.noFailed)}</Text>
                )}

                {resendResult ? (
                  <View style={styles.resultLine} accessibilityLiveRegion="polite">
                    <Ionicons name="information-circle-outline" size={17} color={colors.brandDeep} />
                    <Text style={styles.resultText}>{resendResult}</Text>
                  </View>
                ) : null}
              </View>
            </FxSlide>

            {/* Web .tc-chips — tap par message input me bharta hai. */}
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={styles.chips}
            >
              {chips.map((chip) => (
                <Pressable
                  key={chip.message}
                  onPress={() => {
                    setInput(chip.message);
                    inputRef.current?.focus();
                  }}
                  accessibilityRole="button"
                  accessibilityLabel={tr(lang, chip.label)}
                  hitSlop={6}
                  style={({ pressed }) => [styles.chip, pressed && styles.chipPressed]}
                >
                  <Text style={styles.chipText}>{tr(lang, chip.label)}</Text>
                </Pressable>
              ))}
            </ScrollView>

            {/* Web browser-bar + .tc-msgs + .tc-input ek card me */}
            <FxSlide index={1}>
              <View style={styles.browserBar}>
                <View style={styles.bdots}>
                  <View style={[styles.bdot, { backgroundColor: '#F87171' }]} />
                  <View style={[styles.bdot, { backgroundColor: '#FBBF24' }]} />
                  <View style={[styles.bdot, { backgroundColor: '#34D399' }]} />
                </View>
                <Text style={styles.burl}>/dashboard/chat</Text>
                <AiPulseDot />
              </View>
              <View style={styles.chatBox}>
                {msgs.map((m) =>
                  m.role === 'user' ? (
                    <View key={m.key} style={[styles.bubble, styles.userBubble]}>
                      <Text style={styles.userText}>{m.text}</Text>
                    </View>
                  ) : m.role === 'fail' ? (
                    <View key={m.key} style={[styles.bubble, styles.failBubble]}>
                      <Text style={styles.failText}>{m.text}</Text>
                      <Pressable
                        onPress={() => void send(m.retryText)}
                        disabled={sending}
                        accessibilityRole="button"
                        accessibilityLabel={tr(lang, L.retry)}
                        hitSlop={6}
                        style={({ pressed }) => [styles.retryBtn, pressed && styles.chipPressed]}
                      >
                        <Text style={styles.retryText}>{tr(lang, L.retry)}</Text>
                      </Pressable>
                    </View>
                  ) : (
                    <View key={m.key} style={[styles.bubble, styles.botBubble]}>
                      <BotText text={m.text} />
                    </View>
                  ),
                )}
                {sending ? (
                  <View
                    style={[styles.bubble, styles.botBubble, styles.typingBubble]}
                    accessibilityLiveRegion="polite"
                    accessibilityLabel={tr(lang, L.typing)}
                  >
                    <TypingDots />
                    <Text style={styles.typingText}>{tr(lang, L.typing)}</Text>
                  </View>
                ) : null}
              </View>
              <View style={styles.inputRow}>
                <TextInput
                  ref={(r: unknown) => {
                    inputRef.current = r as typeof inputRef.current;
                  }}
                  value={input}
                  onChangeText={setInput}
                  placeholder={tr(lang, L.inputPh)}
                  placeholderTextColor={colors.faint}
                  accessibilityLabel={tr(lang, L.inputLabel)}
                  returnKeyType="send"
                  onSubmitEditing={() => void send()}
                  editable={!sending}
                  style={styles.input}
                />
                <FxButton
                  variant="tap"
                  onPress={() => void send()}
                  disabled={sending || !input.trim()}
                  accessibilityLabel={tr(lang, L.send)}
                  style={{ ...styles.sendBtn, opacity: sending || !input.trim() ? 0.55 : 1 }}
                  background={<Gradient colors={GRADIENTS.primary} style={styles.btnBg} />}
                >
                  <Text style={styles.sendText}>
                    {sending ? tr(lang, L.sending) : tr(lang, L.send)}
                  </Text>
                </FxButton>
              </View>
            </FxSlide>

            <View style={styles.btnRow}>
              <FxButton
                variant="elastic"
                onPress={clearChat}
                accessibilityLabel={t('audit.clear_screen_only')}
                style={styles.ghostBtn}
              >
                <Text style={styles.ghostText}>{t('audit.clear_screen_only')}</Text>
              </FxButton>
              {onGoHome ? (
                <FxButton
                  variant="roll"
                  onPress={onGoHome}
                  accessibilityLabel={tr(lang, L.goHome)}
                  style={styles.ghostBtn}
                >
                  <Text style={styles.ghostText}>{tr(lang, L.goHome)}</Text>
                </FxButton>
              ) : null}
            </View>

            {hasDelivery ? (
              <>
                <SectionHead
                  title={tr(lang, L.deliveryTitle)}
                  right={tr(lang, L.deliveryCount, { n: String(delivery.length) })}
                />
                <Text style={styles.deliverySub}>{tr(lang, L.deliverySub)}</Text>
                {delivery.length ? (
                  <View style={styles.rows}>
                    {delivery.map((dm, i) => (
                      <View
                        key={dm.key}
                        style={[styles.deliveryRow, i < delivery.length - 1 && styles.rowBorder]}
                      >
                        <View style={styles.rowMain}>
                          <Text style={styles.rowTitle}>{dm.name}</Text>
                          <Text style={styles.rowBody} numberOfLines={2}>
                            {dm.body}
                            {dm.when ? ` · ${dm.when}` : ''}
                          </Text>
                        </View>
                        <Badge
                          kind={dm.badge}
                          label={dm.ticks ? `${dm.ticks} ${dm.statusLabel}` : dm.statusLabel}
                        />
                      </View>
                    ))}
                  </View>
                ) : (
                  <Text style={styles.noFailed}>{tr(lang, L.deliveryEmpty)}</Text>
                )}
              </>
            ) : null}

            <BoldNote>
              {tr(lang, L.notePre)}
              <Text style={styles.bold}>{tr(lang, L.noteBold1)}</Text>
              {tr(lang, L.noteMid)}
              <Text style={styles.bold}>{tr(lang, L.noteBold2)}</Text>
              {tr(lang, L.notePost)}
            </BoldNote>
          </>
        ) : null}
      </ScrollView>
      <ConfirmPopup
        visible={confirmClear}
        title={t('hf.sure')}
        message={`${tr(lang, L.clearConfirm)} ${t('audit.clear_screen_note')}`}
        confirmLabel={t('audit.clear_screen_only')}
        cancelLabel={t('common.confirm_no')}
        danger
        onConfirm={() => void doClearChat()}
        onCancel={() => setConfirmClear(false)}
      />
    </View>
  );
}

export default TestChatScreen;

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  root: { flex: 1, backgroundColor: colors.bg },
  content: {
    padding: 16,
    paddingBottom: 28,
    gap: 12,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
  },
  failedCard: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
    gap: 10,
  },
  failedCardWarn: { borderColor: '#F3C2C2', backgroundColor: '#FFFDF5' },
  failedHead: { flexDirection: 'row', alignItems: 'center', gap: 9 },
  failedIcon: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  failedTitle: { flex: 1, fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  failedCountText: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandDeep },
  failedBanner: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 19, color: '#92400E' },
  failRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
    paddingVertical: 10,
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  rowMain: { flex: 1, gap: 2 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandInk },
  rowBody: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 17, color: '#45698C' },
  failError: { fontFamily: fonts.body, fontSize: 12, lineHeight: 16, color: '#DC2626' },
  noFailed: { fontFamily: fonts.body, fontSize: 13.5, color: '#45698C' },
  resendBtn: {
    paddingVertical: 9,
    minHeight: 44,
    borderRadius: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
    paddingHorizontal: 13,
  },
  btnBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  resendText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  resendSuccessText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  resultLine: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'flex-start',
    backgroundColor: colors.surface2,
    borderRadius: 10,
    padding: 11,
  },
  resultText: {
    flex: 1,
    fontFamily: fonts.bodySemi,
    fontSize: 13,
    lineHeight: 19,
    color: colors.brandInk,
  },
  chips: { flexDirection: 'row', gap: 6, paddingVertical: 2, paddingRight: 8 },
  chip: {
    minHeight: 36,
    paddingHorizontal: 12,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipPressed: { backgroundColor: colors.accentSoft, transform: [{ scale: 0.97 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.ink2 },
  browserBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: '#F5FAFF',
    borderWidth: 1,
    borderColor: colors.line,
    borderBottomWidth: 0,
    borderTopLeftRadius: 18,
    borderTopRightRadius: 18,
    paddingVertical: 11,
    paddingHorizontal: 14,
  },
  bdots: { flexDirection: 'row', gap: 6 },
  bdot: { width: 10, height: 10, borderRadius: 5 },
  burl: { flex: 1, fontFamily: fonts.bodyMedium, fontSize: 12.5, color: colors.muted },
  chatBox: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    padding: 16,
    gap: 10,
    minHeight: 264,
  },
  bubble: { maxWidth: '82%', paddingVertical: 11, paddingHorizontal: 15, borderRadius: 16 },
  botBubble: {
    alignSelf: 'flex-start',
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.line,
    borderBottomLeftRadius: 5,
  },
  userBubble: {
    alignSelf: 'flex-end',
    backgroundColor: colors.brand,
    borderBottomRightRadius: 5,
  },
  failBubble: {
    alignSelf: 'flex-start',
    backgroundColor: '#FDECEC',
    borderWidth: 1,
    borderColor: '#F3C2C2',
    borderBottomLeftRadius: 5,
    gap: 8,
  },
  botText: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 23, color: colors.ink2 },
  userText: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 23, color: '#fff' },
  failText: { fontFamily: fonts.bodySemi, fontSize: 13.5, lineHeight: 20, color: '#B91C1C' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  retryBtn: {
    paddingVertical: 9,
    alignSelf: 'flex-start',
    minHeight: 44,
    paddingHorizontal: 13,
    borderRadius: 10,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  retryText: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brandDeep },
  typingBubble: { flexDirection: 'row', alignItems: 'center', gap: 9 },
  dots: { flexDirection: 'row', gap: 4, alignItems: 'center' },
  dot: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.brand },
  typingText: { fontFamily: fonts.bodyMedium, fontSize: 13, color: '#45698C' },
  inputRow: {
    flexDirection: 'row',
    gap: 8,
    padding: 11,
    borderWidth: 1,
    borderColor: colors.line,
    borderTopWidth: 0,
    backgroundColor: '#fff',
    borderBottomLeftRadius: 18,
    borderBottomRightRadius: 18,
  },
  input: {
    paddingVertical: 9,
    flex: 1,
    minWidth: 0,
    minHeight: 43,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    paddingHorizontal: 14,
    fontFamily: fonts.body,
    fontSize: 14.5,
    color: colors.ink2,
  },
  sendBtn: {
    paddingVertical: 9,
    minHeight: 43,
    minWidth: 84,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
    paddingHorizontal: 13,
  },
  sendText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: '#fff' },
  btnRow: { flexDirection: 'row', gap: 8 },
  ghostBtn: {
    minHeight: 43,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  ghostText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  deliverySub: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C' },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
    paddingHorizontal: 13,
  },
  deliveryRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 10, paddingVertical: 12 },
});
