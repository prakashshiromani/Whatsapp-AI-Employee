// Review setup — web onboarding.html ka 4-step wizard hu-bahu:
// 1 Type, 2 Price list, 3 Draft check, 4 WhatsApp + go-live checklist.
// Step 1 ka Continue aur aakhri Open dashboard asal API save par hi
// aage badhta hai; nakli tick/success kabhi nahi. Documents/Settings
// ke button tabhi dikhte hain jab coordinator handler de.
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { apiRequest, ApiError } from '../../api/client';
import { useSession } from '../../auth/session';
import { useActionError } from '../../components/ActionUi';
import { Badge, ErrorCard, FxSlide, LoadingCard, NoteLine, PageTitle, money } from '../../components/DataUi';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { FxPop } from '../../components/fx';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { useI18n, type Lang } from '../../i18n';
import { playSound } from '../../sound';
import { colors, fonts, radius } from '../../theme';

// Web app/i18n.py ke onboarding shabd hu-bahu.
const STRINGS: Record<string, Record<Lang, string>> = {
 "onboarding.title": {
  "hinglish": "Pehli baar setup",
  "english": "First-time setup",
  "hindi": "पहली बार सेटअप"
 },
 "onboarding.sub": {
  "hinglish": "4 step · lagbhag 10 minute · code ya training nahi chahiye",
  "english": "4 steps · about 10 minutes · no code or training needed",
  "hindi": "4 चरण · लगभग 10 मिनट · कोड या प्रशिक्षण नहीं चाहिए"
 },
 "onboarding.dot_type": {
  "hinglish": "Type",
  "english": "Type",
  "hindi": "प्रकार"
 },
 "onboarding.dot_price": {
  "hinglish": "Price list",
  "english": "Price list",
  "hindi": "कीमत सूची"
 },
 "onboarding.dot_draft": {
  "hinglish": "Draft check",
  "english": "Draft check",
  "hindi": "ड्राफ़्ट जाँच"
 },
 "onboarding.dot_whatsapp": {
  "hinglish": "WhatsApp",
  "english": "WhatsApp",
  "hindi": "WhatsApp"
 },
 "onboarding.step1_title": {
  "hinglish": "Step 1 · Business type chuno",
  "english": "Step 1 · Choose your business type",
  "hindi": "चरण 1 · व्यवसाय का प्रकार चुनें"
 },
 "onboarding.step1_note": {
  "hinglish": "Type chunte hi template taiyaar — engine sab ke liye ek hi hai, sirf config badalti hai, code nahi.",
  "english": "Picking a type readies the template — one engine for everyone, only the config changes, not the code.",
  "hindi": "प्रकार चुनते ही टेम्पलेट तैयार — इंजन सबके लिए एक ही है, सिर्फ़ कॉन्फ़िग बदलती है, कोड नहीं।"
 },
 "onboarding.pick_type_hint": {
  "hinglish": "Ek type chuno",
  "english": "Choose one type",
  "hindi": "एक प्रकार चुनें"
 },
 "onboarding.next": {
  "hinglish": "Aage badho",
  "english": "Continue",
  "hindi": "आगे बढ़ें"
 },
 "onboarding.step2_title": {
  "hinglish": "Step 2 · Price list dalo",
  "english": "Step 2 · Add your price list",
  "hindi": "चरण 2 · कीमत सूची डालें"
 },
 "onboarding.step2_card_title": {
  "hinglish": "Price list ki PDF ya photo",
  "english": "Price list PDF or photo",
  "hindi": "कीमत सूची की PDF या फ़ोटो"
 },
 "onboarding.step2_card_sub": {
  "hinglish": "Documents me dalo — price draft banega, Confirm par live hoga",
  "english": "Add it in Documents — a price draft is created, live only on Confirm",
  "hindi": "दस्तावेज़ों में डालें — कीमत का ड्राफ़्ट बनेगा, Confirm पर चालू होगा"
 },
 "onboarding.step2_choose_file": {
  "hinglish": "File chuno",
  "english": "Choose file",
  "hindi": "फ़ाइल चुनें"
 },
 "onboarding.step2_return_line": {
  "hinglish": "File dalne ke baad wapas yahin aao — Step 3 me price draft check hoga.",
  "english": "After adding the file, come back here — the price draft is checked in Step 3.",
  "hindi": "फ़ाइल डालने के बाद वापस यहीं आएँ — चरण 3 में कीमत ड्राफ़्ट जाँच होगा।"
 },
 "onboarding.step2_return_link": {
  "hinglish": "Onboarding par wapas aao",
  "english": "Back to onboarding",
  "hindi": "ऑनबोर्डिंग पर वापस आएँ"
 },
 "onboarding.step2_note": {
  "hinglish": "Bina price list ke AI price nahi bolega — seedha handoff karega.",
  "english": "Without a price list the AI won't quote prices — it will hand off instead.",
  "hindi": "बिना कीमत सूची के AI कीमत नहीं बोलेगा — सीधे हैंडऑफ करेगा।"
 },
 "onboarding.back": {
  "hinglish": "Peeche",
  "english": "Back",
  "hindi": "पीछे"
 },
 "onboarding.step3_title": {
  "hinglish": "Step 3 · Draft check karo",
  "english": "Step 3 · Check the draft",
  "hindi": "चरण 3 · ड्राफ़्ट देखें"
 },
 "onboarding.step3_text": {
  "hinglish": "Price list se bana draft neeche hai. Har price check karo — Confirm karne par hi ye price live honge, tab tak bot purana price bolega.",
  "english": "The draft made from your price list is below. Check every price — these prices go live only when you Confirm; until then the bot quotes the old price.",
  "hindi": "कीमत सूची से बना ड्राफ़्ट नीचे है। हर कीमत देखें — Confirm करने पर ही ये कीमतें चालू होंगी, तब तक बॉट पुरानी कीमत बोलेगा।"
 },
 "onboarding.step3_note": {
  "hinglish": "Confirm ke baad bhi purana price wapas la sakte ho — Documents page par \"Purana price wapas lao\" milega.",
  "english": "Even after Confirm you can bring the old prices back — \"Bring back old prices\" is on the Documents page.",
  "hindi": "Confirm के बाद भी पुरानी कीमत वापस ला सकते हैं — Documents पेज पर \"पुरानी कीमत वापस लाएँ\" मिलेगा।"
 },
 "onboarding.step3_no_price_line": {
  "hinglish": "Abhi price draft nahi hai — price list nahi dali, ya draft Confirm/hataya ja chuka hai. Bina price list ke AI price nahi bolega.",
  "english": "There is no price draft right now — no price list added yet, or the draft was already confirmed/discarded. Without a price list the AI will not quote prices.",
  "hindi": "अभी कीमत ड्राफ़्ट नहीं है — कीमत सूची नहीं डाली, या ड्राफ़्ट Confirm/हटाया जा चुका है। बिना कीमत सूची के AI कीमत नहीं बोलेगा।"
 },
 "onboarding.step3_upload_link": {
  "hinglish": "Price list Documents me dalo",
  "english": "Add the price list in Documents",
  "hindi": "कीमत सूची दस्तावेज़ों में डालें"
 },
 "onboarding.step3_skip": {
  "hinglish": "Baad me dalunga",
  "english": "I will add it later",
  "hindi": "बाद में डालूँगा"
 },
 "onboarding.step4_title": {
  "hinglish": "Step 4 · WhatsApp jodo",
  "english": "Step 4 · Connect WhatsApp",
  "hindi": "चरण 4 · WhatsApp जोड़ें"
 },
 "onboarding.step4_done": {
  "hinglish": "Setup ho gaya — AI employee taiyaar hai. Test message bhej diya gaya hai.",
  "english": "Setup done — your AI employee is ready. A test message has been sent.",
  "hindi": "सेटअप हो गया — AI कर्मचारी तैयार है। टेस्ट संदेश भेज दिया गया है।"
 },
 "onboarding.step4_number_label": {
  "hinglish": "WhatsApp number",
  "english": "WhatsApp number",
  "hindi": "WhatsApp नंबर"
 },
 "onboarding.step4_number_missing": {
  "hinglish": "Abhi number connect nahi hai",
  "english": "Number not connected yet",
  "hindi": "अभी नंबर जुड़ा नहीं है"
 },
 "onboarding.step4_pending_badge": {
  "hinglish": "Pending",
  "english": "Pending",
  "hindi": "बाकी है"
 },
 "onboarding.step4_pending_text": {
  "hinglish": "Number connect karke apne phone se bot ko “Namaste” bhejo — message aate hi setup poora ho jayega.",
  "english": "Connect the number and send “Namaste” to the bot from your phone — setup completes as soon as the message arrives.",
  "hindi": "नंबर जोड़कर अपने फ़ोन से बॉट को “नमस्ते” भेजें — संदेश आते ही सेटअप पूरा हो जाएगा।"
 },
 "onboarding.step4_connect": {
  "hinglish": "WhatsApp connect karo",
  "english": "Connect WhatsApp",
  "hindi": "WhatsApp जोड़ें"
 },
 "onboarding.step4_open_dashboard": {
  "hinglish": "Dashboard kholo — Aaj ka Din",
  "english": "Open dashboard — Today",
  "hindi": "डैशबोर्ड खोलें — आज का दिन"
 },
 "onboarding.checklist_title": {
  "hinglish": "Go-live checklist",
  "english": "Go-live checklist",
  "hindi": "चालू होने की सूची"
 },
 "onboarding.checklist_sub": {
  "hinglish": "tick sirf asal sthiti par",
  "english": "ticks only on the real status",
  "hindi": "निशान सिर्फ़ असली स्थिति पर"
 },
 "onboarding.checklist_done": {
  "hinglish": "Ho gaya",
  "english": "Done",
  "hindi": "हो गया"
 },
 "onboarding.checklist_note": {
  "hinglish": "Note",
  "english": "Note",
  "hindi": "नोट"
 },
 "onboarding.checklist_pending": {
  "hinglish": "Baaki hai",
  "english": "Pending",
  "hindi": "बाकी है"
 },
 "settings.audience": {
  "hinglish": "Shop kis ke liye hai",
  "english": "Who is this shop for",
  "hindi": "Shop किसके लिए है"
 },
 "settings.audience_sub": {
  "hinglish": "Bot ladies/gents wale sawal ka jawab isi se dega. Na chuno to aisa sawal team ko jayega, bot andaza nahi lagayega.",
  "english": "The bot answers ladies/gents questions from this. If unset, such questions go to the team; the bot will not guess.",
  "hindi": "Bot ladies/gents वाले सवाल का जवाब इसी से देगा। न चुनो तो ऐसा सवाल team को जाएगा, bot अंदाज़ा नहीं लगाएगा।"
 },
 "settings.audience_mens": {
  "hinglish": "Sirf gents",
  "english": "Men only",
  "hindi": "सिर्फ gents"
 },
 "settings.audience_womens": {
  "hinglish": "Sirf ladies",
  "english": "Women only",
  "hindi": "सिर्फ ladies"
 },
 "settings.audience_both": {
  "hinglish": "Dono",
  "english": "Both",
  "hindi": "दोनों"
 },
 "settings.audience_unset": {
  "hinglish": "Abhi nahi batana",
  "english": "Not set yet",
  "hindi": "अभी नहीं बताना"
 }
};

const EXTRA: Record<string, Record<Lang, string>> = {
  saved: { hinglish: 'Save ho gaya', english: 'Saved', hindi: 'सेव हो गया' },
  back: { hinglish: 'Peeche', english: 'Back', hindi: 'पीछे' },
  staff_note: {
    hinglish: 'Tum staff login se aaye ho — setup dekh sakte ho, badlav sirf owner kar sakta hai.',
    english: 'You are signed in with a staff login — you can view setup, only the owner can change it.',
    hindi: 'आप स्टाफ़ लॉगिन से आए हैं — सेटअप देख सकते हैं, बदलाव सिर्फ़ मालिक कर सकता है।',
  },
  wa_web_note: {
    hinglish: 'WhatsApp connect web dashboard ke Settings se hota hai — app me sirf asal status dikhta hai.',
    english: 'WhatsApp connect happens in Settings on the web dashboard — the app only shows the real status.',
    hindi: 'WhatsApp कनेक्ट वेब डैशबोर्ड की सेटिंग्स से होता है — ऐप में सिर्फ़ असली स्थिति दिखती है।',
  },
  draft_row: { hinglish: 'Draft price', english: 'Draft price', hindi: 'ड्राफ़्ट कीमत' },
  step_of: { hinglish: 'Step {n} of 4', english: 'Step {n} of 4', hindi: 'चरण {n} / 4' },
};

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (o: Obj, ...keys: string[]): string => {
  for (const k of keys) if (typeof o[k] === 'string' && o[k]) return o[k] as string;
  for (const k of keys) if (typeof o[k] === 'number') return String(o[k]);
  return '';
};
const num = (o: Obj, ...keys: string[]): number | null => {
  for (const k of keys) {
    if (typeof o[k] === 'number' && Number.isFinite(o[k])) return o[k] as number;
    if (typeof o[k] === 'string' && o[k] !== '' && Number.isFinite(Number(o[k]))) return Number(o[k]);
  }
  return null;
};
const bool = (o: Obj, ...keys: string[]): boolean | null => {
  for (const k of keys) {
    if (typeof o[k] === 'boolean') return o[k] as boolean;
    if (o[k] === 1 || o[k] === '1') return true;
    if (o[k] === 0 || o[k] === '0') return false;
  }
  return null;
};

const TYPE_META: Record<string, { label: string; meta: string; icon: keyof typeof Ionicons.glyphMap }> = {
  salon: { label: 'Salon', meta: 'Service · Slot · Booking', icon: 'cut-outline' },
  kirana: { label: 'Kirana', meta: 'Item · Delivery time · Order', icon: 'basket-outline' },
  clinic: { label: 'Clinic', meta: 'Service · Slot · Appointment', icon: 'medkit-outline' },
  coaching: { label: 'Coaching', meta: 'Course · Batch time · Admission', icon: 'school-outline' },
};

export function SetupReviewScreen({
  onBack,
  onOpenDocuments,
  onOpenSettings,
  onFinish,
}: {
  onBack?: () => void;
  onOpenDocuments?: () => void;
  onOpenSettings?: () => void;
  onFinish?: () => void;
} = {}) {
  const { lang, t } = useI18n();
  const { showToast } = useToast();
  const actionError = useActionError();
  const qc = useQueryClient();
  const { state } = useSession();
  const user = state.status === 'signedIn' ? state.user : null;
  const isOwner = user?.role === 'owner';

  const s = useCallback(
    (key: string, vars?: Record<string, string>) => {
      let text = STRINGS[key]?.[lang] ?? EXTRA[key]?.[lang] ?? STRINGS[key]?.english ?? EXTRA[key]?.english;
      if (!text) return t(key, vars);
      if (vars) for (const [k, v] of Object.entries(vars)) text = text.replaceAll(`{${k}}`, v);
      return text;
    },
    [lang, t],
  );

  const q = useQuery({
    queryKey: ['setup-review'],
    queryFn: () => apiRequest<Obj>('/setup-review'),
  });
  const data = obj(q.data);
  const profile = obj(data.profile ?? data.business);
  const whatsapp = obj(data.whatsapp ?? data.wa);
  const draft = obj(data.draft ?? data.draft_panel ?? data.price_draft);
  const draftRows = arr(draft.rows ?? draft.items ?? data.draft_rows ?? data.services).map((r) => {
    const o = obj(r);
    return {
      id: str(o, 'id') || str(o, 'name'),
      name: str(o, 'name', 'service_name', 'item_name'),
      price: num(o, 'price_inr', 'price', 'draft_price_inr', 'amount_inr'),
      livePrice: num(o, 'live_price_inr', 'current_price_inr'),
    };
  }).filter((r) => r.name);
  const hasDraft = bool(data, 'has_draft') ?? (draftRows.length > 0 || Object.keys(draft).length > 0);
  const typesFromApi = arr(data.types).map((r) => {
    const o = obj(r);
    const key = str(o, 'key', 'value', 'type');
    return {
      key,
      label: str(o, 'label', 'name') || TYPE_META[key]?.label || key,
      meta: str(o, 'detail', 'meta') || TYPE_META[key]?.meta || '',
      icon: TYPE_META[key]?.icon ?? ('briefcase-outline' as const),
    };
  }).filter((x) => x.key);
  const types = typesFromApi.length
    ? typesFromApi
    : Object.entries(TYPE_META).map(([key, v]) => ({ key, label: v.label, meta: v.meta, icon: v.icon }));
  const checklist = arr(data.go_live_checklist ?? data.checklist).map((r) => {
    const o = obj(r);
    return {
      label: str(o, 'label', 'title'),
      note: str(o, 'note', 'sub', 'detail'),
      done: (o.done === null ? null : bool(o, 'done', 'is_done')) as boolean | null,
      link: str(o, 'link'),
      linkLabel: str(o, 'link_label'),
    };
  }).filter((x) => x.label);
  const waConnected =
    bool(whatsapp, 'connected', 'is_connected') ??
    bool(data, 'wa_connected', 'whatsapp_connected') ??
    str(whatsapp, 'state', 'status').toLowerCase() === 'connected';
  const waMasked =
    str(whatsapp, 'number_masked', 'masked_number', 'phone_number_id_masked', 'number') ||
    str(data, 'wa_number_masked');

  const [step, setStep] = useState(1);
  const [bizType, setBizType] = useState('');
  const [audience, setAudience] = useState('');
  const [btnState, setBtnState] = useState<Record<string, FxButtonState>>({});
  const [error, setError] = useState('');
  const lock = useRef(new Set<string>());
  const inited = useRef(false);

  useEffect(() => {
    if (!q.data || inited.current) return;
    inited.current = true;
    setBizType(str(data, 'biz_type', 'type') || str(profile, 'biz_type', 'type', 'business_type'));
    setAudience(str(data, 'audience') || str(profile, 'audience'));
    const initial = num(data, 'wizard_step', 'step', 'current_step');
    if (initial && initial >= 1 && initial <= 4) setStep(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data]);

  const save = useCallback(
    async (key: string, body: Obj, after: () => void) => {
      if (lock.current.has(key)) return;
      lock.current.add(key);
      setError('');
      setBtnState((b) => ({ ...b, [key]: 'busy' }));
      try {
        await apiRequest(body.step === 4 ? '/setup-review/finish' : '/setup-review/type', { method: 'POST', body: body.step === 4 ? {} : { biz_type: body.biz_type, audience: body.audience } });
        setBtnState((b) => ({ ...b, [key]: 'success' }));
        showToast(s('saved'), 'success');
        void qc.invalidateQueries({ queryKey: ['setup-review'] });
        void qc.invalidateQueries({ queryKey: ['settings'] });
        setTimeout(() => {
          setBtnState((b) => ({ ...b, [key]: 'idle' }));
          after();
        }, 650);
      } catch (e) {
        setBtnState((b) => ({ ...b, [key]: 'idle' }));
        setError(e instanceof ApiError && e.code === 'validation_error' && e.message ? e.message : actionError(e));
        void playSound('error');
      } finally {
        lock.current.delete(key);
      }
    },
    [actionError, qc, s, showToast],
  );

  const dots = [
    s('onboarding.dot_type'),
    s('onboarding.dot_price'),
    s('onboarding.dot_draft'),
    s('onboarding.dot_whatsapp'),
  ];

  const primaryBtn = (key: string, label: string, onPress: () => void, disabled = false) => (
    <FxButton
      variant={key === 'finish' ? 'confirm' : 'morph'}
      state={btnState[key] ?? 'idle'}
      disabled={disabled}
      onPress={onPress}
      accessibilityLabel={label}
      outerStyle={styles.primaryOuter}
      style={{ ...styles.primaryBtn, ...(disabled ? styles.btnDisabled : null) }}
      background={<Gradient colors={GRADIENTS.primary} style={styles.btnBg} />}
      busyContent={<Text style={styles.primaryText}>{t('common.loading')}</Text>}
      successContent={<Text style={styles.successText}>✓ {s('saved')}</Text>}
    >
      <Text style={styles.primaryText}>{label}</Text>
    </FxButton>
  );
  const ghostBtn = (label: string, onPress: () => void) => (
    <FxButton
      variant="tap"
      onPress={onPress}
      accessibilityLabel={label}
      outerStyle={styles.primaryOuter}
      style={styles.ghostBtn}
    >
      <Text style={styles.ghostText}>{label}</Text>
    </FxButton>
  );
  const foot = (backTo: number | null, next: React.ReactNode) => (
    <View style={styles.foot}>
      {backTo ? (
        <Pressable
          onPress={() => setStep(backTo)}
          accessibilityRole="button"
          accessibilityLabel={s('onboarding.back')}
          style={styles.backLink}
        >
          <Text style={styles.backLinkText}>← {s('onboarding.back')}</Text>
        </Pressable>
      ) : (
        <View style={styles.backLink} />
      )}
      {next}
    </View>
  );
  const note = (text: string) => (
    <View style={styles.obNote}>
      <Ionicons name="information-circle-outline" size={18} color={colors.accentDeep} />
      <Text style={styles.obNoteText}>{text}</Text>
    </View>
  );

  return (
    <View style={styles.root}>
      <ScrollView
        contentContainerStyle={styles.content}
        removeClippedSubviews
        refreshControl={
          <RefreshControl refreshing={q.isRefetching} onRefresh={() => void q.refetch()} colors={[colors.brand]} tintColor={colors.brand} />
        }
      >
        {onBack ? (
          <Pressable onPress={onBack} accessibilityRole="button" accessibilityLabel={s('back')} style={styles.backBtn}>
            <Ionicons name="chevron-back" size={20} color={colors.brandDeep} />
            <Text style={styles.backText}>{s('back')}</Text>
          </Pressable>
        ) : null}
        <PageTitle title={s('onboarding.title')} sub={s('onboarding.sub')} />
        {!isOwner ? <NoteLine icon="lock-closed-outline" text={s('staff_note')} /> : null}
        {!q.data && q.isPending ? <LoadingCard /> : null}
        {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

        {q.data ? (
          <>
            <View style={styles.progress} accessibilityLabel={s('step_of', { n: String(step) })}>
              {dots.map((label, i) => {
                const n = i + 1;
                const active = step === n;
                const done = step > n;
                return (
                  <Pressable
                    key={label}
                    onPress={() => setStep(n)}
                    accessibilityRole="button"
                    accessibilityLabel={`${n}. ${label}`}
                    accessibilityState={{ selected: active }}
                    style={styles.dotWrap}
                  >
                    {active ? (
                      <Gradient colors={GRADIENTS.chip} style={styles.dotActive}>
                        <Text style={styles.dotNumActive}>{n}</Text>
                      </Gradient>
                    ) : (
                      <View style={[styles.dot, done && styles.dotDone]}>
                        {done ? (
                          <Ionicons name="checkmark" size={15} color="#15803D" />
                        ) : (
                          <Text style={styles.dotNum}>{n}</Text>
                        )}
                      </View>
                    )}
                    <Text style={[styles.dotLabel, active && styles.dotLabelActive]} numberOfLines={1}>{label}</Text>
                  </Pressable>
                );
              })}
            </View>
            {error ? (
              <Text style={styles.errorText} accessibilityLiveRegion="polite">{error}</Text>
            ) : null}

            {step === 1 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step1_title')}</Text>
                <View style={styles.typeGrid}>
                  {types.map((tp) => {
                    const active = bizType === tp.key;
                    return (
                      <Pressable
                        key={tp.key}
                        disabled={!isOwner}
                        onPress={() => setBizType(tp.key)}
                        accessibilityRole="button"
                        accessibilityLabel={tp.label}
                        accessibilityState={{ selected: active, disabled: !isOwner }}
                        style={({ pressed }) => [
                          styles.typeCard,
                          active && styles.typeCardActive,
                          pressed && styles.chipPressed,
                        ]}
                      >
                        {active ? (
                          <FxPop style={styles.typeCheck}>
                            <View style={styles.typeCheckCircle}>
                              <Ionicons name="checkmark" size={14} color="#fff" />
                            </View>
                          </FxPop>
                        ) : null}
                        <View style={styles.iconBox}>
                          <Ionicons name={tp.icon} size={22} color={colors.accentDeep} />
                        </View>
                        <Text style={styles.typeName}>{tp.label}</Text>
                        <Text style={styles.rowSub}>{tp.meta}</Text>
                      </Pressable>
                    );
                  })}
                </View>
                <View style={styles.card}>
                  <View style={styles.formBlock}>
                    <Text style={styles.rowTitle}>{s('settings.audience')}</Text>
                    <Text style={styles.rowSub}>{s('settings.audience_sub')}</Text>
                    <View style={styles.chipRow}>
                      {[
                        { value: 'mens', label: s('settings.audience_mens') },
                        { value: 'womens', label: s('settings.audience_womens') },
                        { value: 'both', label: s('settings.audience_both') },
                        { value: '', label: s('settings.audience_unset') },
                      ].map((o) => {
                        const active = audience === o.value;
                        return (
                          <Pressable
                            key={o.value || 'unset'}
                            disabled={!isOwner}
                            onPress={() => setAudience(o.value)}
                            accessibilityRole="button"
                            accessibilityLabel={o.label}
                            accessibilityState={{ selected: active, disabled: !isOwner }}
                            style={({ pressed }) => [pressed && isOwner && styles.chipPressed]}
                          >
                            {active ? (
                              <Gradient colors={GRADIENTS.chip} style={styles.chipActive}>
                                <Text style={styles.chipTextActive}>{o.label}</Text>
                              </Gradient>
                            ) : (
                              <View style={styles.chip}><Text style={styles.chipText}>{o.label}</Text></View>
                            )}
                          </Pressable>
                        );
                      })}
                    </View>
                  </View>
                </View>
                {note(s('onboarding.step1_note'))}
                {!bizType ? <Text style={styles.hint}>{s('onboarding.pick_type_hint')}</Text> : null}
                {primaryBtn(
                  'step1',
                  s('onboarding.next'),
                  () => {
                    if (!isOwner) {
                      setStep(2);
                      return;
                    }
                    void save('step1', { biz_type: bizType, audience, step: 1 }, () => setStep(2));
                  },
                  !bizType,
                )}
              </FxSlide>
            ) : null}

            {step === 2 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step2_title')}</Text>
                <View style={styles.card}>
                  <View style={styles.row}>
                    <View style={styles.iconBox}><Ionicons name="document-text-outline" size={20} color={colors.accentDeep} /></View>
                    <View style={styles.main}>
                      <Text style={styles.rowTitle}>{s('onboarding.step2_card_title')}</Text>
                      <Text style={styles.rowSub}>{s('onboarding.step2_card_sub')}</Text>
                    </View>
                  </View>
                </View>
                {onOpenDocuments ? primaryBtn('docs', s('onboarding.step2_choose_file'), onOpenDocuments) : null}
                <Text style={styles.returnLine}>
                  {s('onboarding.step2_return_line')} {s('onboarding.step2_return_link')}
                </Text>
                {note(s('onboarding.step2_note'))}
                {foot(1, primaryBtn('step2', s('onboarding.next'), () => setStep(3)))}
              </FxSlide>
            ) : null}

            {step === 3 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step3_title')}</Text>
                {hasDraft ? (
                  <>
                    <Text style={styles.bodyText}>{s('onboarding.step3_text')}</Text>
                    {draftRows.length ? (
                      <View style={styles.card}>
                        {draftRows.map((r, i) => (
                          <View key={r.id || `${r.name}-${i}`} style={[styles.row, i > 0 && styles.rowBorderTop]}>
                            <View style={styles.main}>
                              <Text style={styles.rowTitle}>{r.name}</Text>
                              {r.livePrice !== null ? (
                                <Text style={styles.rowSub}>{money(r.livePrice)} → {r.price !== null ? money(r.price) : '—'}</Text>
                              ) : (
                                <Text style={styles.rowSub}>{s('draft_row')}</Text>
                              )}
                            </View>
                            <Text style={styles.price}>{r.price !== null ? money(r.price) : '—'}</Text>
                          </View>
                        ))}
                      </View>
                    ) : null}
                    {note(s('onboarding.step3_note'))}
                    {foot(2, primaryBtn('step3', s('onboarding.next'), () => setStep(4)))}
                  </>
                ) : (
                  <>
                    <Text style={styles.bodyText}>{s('onboarding.step3_no_price_line')}</Text>
                    {onOpenDocuments ? ghostBtn(s('onboarding.step3_upload_link'), onOpenDocuments) : null}
                    <Text style={styles.returnLine}>
                      {s('onboarding.step2_return_line')} {s('onboarding.step2_return_link')}
                    </Text>
                    {foot(2, primaryBtn('step3skip', s('onboarding.step3_skip'), () => setStep(4)))}
                  </>
                )}
              </FxSlide>
            ) : null}

            {step === 4 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step4_title')}</Text>
                {waConnected ? (
                  <View style={styles.successCard}>
                    <View style={styles.tickCircle}>
                      <Ionicons name="checkmark" size={18} color="#15803D" />
                    </View>
                    <Text style={styles.successCardText}>{s('onboarding.step4_done')}</Text>
                  </View>
                ) : (
                  <>
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        <Text style={styles.rowTitle}>{s('onboarding.step4_number_label')}</Text>
                        <Text style={styles.rowSub}>{waMasked || s('onboarding.step4_number_missing')}</Text>
                        <View style={styles.pendingRow}>
                          <Badge kind="warm" label={s('onboarding.step4_pending_badge')} />
                          <Text style={[styles.rowSub, styles.main]}>{s('onboarding.step4_pending_text')}</Text>
                        </View>
                      </View>
                    </View>
                    <NoteLine text={s('wa_web_note')} />
                    {onOpenSettings ? ghostBtn(s('onboarding.step4_connect'), onOpenSettings) : null}
                  </>
                )}
                {foot(
                  3,
                  primaryBtn('finish', s('onboarding.step4_open_dashboard'), () => {
                    if (!isOwner) {
                      onFinish?.();
                      return;
                    }
                    void save(
                      'finish',
                      { biz_type: bizType, audience, step: 4, finished: true },
                      () => onFinish?.(),
                    );
                  }),
                )}
                {checklist.length ? (
                  <View style={styles.card}>
                    <View style={styles.formBlock}>
                      <Text style={styles.rowTitle}>{s('onboarding.checklist_title')}</Text>
                      <Text style={styles.rowSub}>{s('onboarding.checklist_sub')}</Text>
                    </View>
                    {checklist.map((item, i) => (
                      <View key={`${item.label}-${i}`} style={[styles.row, styles.rowBorderTop]}>
                        <View style={styles.main}>
                          <Text style={styles.rowTitle}>{item.label}</Text>
                          {item.note ? <Text style={styles.rowSub}>{item.note}</Text> : null}
                          {item.link && item.done === false && item.linkLabel ? (
                            <Text style={styles.checkLink}>{item.linkLabel} ›</Text>
                          ) : null}
                        </View>
                        <Badge
                          kind={item.done ? 'ok' : item.done === null ? 'cold' : 'warm'}
                          label={
                            item.done
                              ? s('onboarding.checklist_done')
                              : item.done === null
                                ? s('onboarding.checklist_note')
                                : s('onboarding.checklist_pending')
                          }
                        />
                      </View>
                    ))}
                  </View>
                ) : null}
              </FxSlide>
            ) : null}
          </>
        ) : null}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  content: { padding: 16, paddingBottom: 32, gap: 12, width: '100%', maxWidth: 560, alignSelf: 'center' },
  backBtn: { flexDirection: 'row', alignItems: 'center', gap: 2, minHeight: 44, alignSelf: 'flex-start' },
  backText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  progress: { flexDirection: 'row', backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, paddingVertical: 12, paddingHorizontal: 6 },
  dotWrap: { flex: 1, alignItems: 'center', gap: 5, minHeight: 52, justifyContent: 'center' },
  dot: { width: 32, height: 32, borderRadius: 16, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  dotDone: { backgroundColor: '#E7F6EC', borderColor: '#BBE7C8' },
  dotActive: { width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center', shadowColor: colors.brand, shadowOpacity: 0.25, shadowRadius: 6, shadowOffset: { width: 0, height: 3 }, elevation: 3 },
  dotNum: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.muted },
  dotNumActive: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#fff' },
  dotLabel: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: colors.muted },
  dotLabelActive: { color: colors.brandDeep, fontFamily: fonts.bodyBold },
  errorText: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 19, color: '#DC2626' },
  stepTitle: { fontFamily: fonts.headingSemi, fontSize: 20, color: colors.brandInk, marginBottom: 12 },
  typeGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginBottom: 12 },
  typeCard: { width: '48%', flexGrow: 1, backgroundColor: colors.surface, borderWidth: 1.5, borderColor: colors.line, borderRadius: radius.card, padding: 14, gap: 5, minHeight: 118 },
  typeCardActive: { borderColor: colors.brand, backgroundColor: colors.surface2 },
  typeCheck: { position: 'absolute', top: 10, right: 10 },
  typeCheckCircle: { width: 24, height: 24, borderRadius: 12, backgroundColor: colors.brand, alignItems: 'center', justifyContent: 'center' },
  iconBox: { width: 40, height: 40, borderRadius: 11, backgroundColor: colors.surface2, alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  typeName: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandInk },
  card: { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, overflow: 'hidden', paddingVertical: 4, marginBottom: 12 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, paddingHorizontal: 13, paddingVertical: 11, minHeight: 58 },
  rowBorderTop: { borderTopWidth: 1, borderTopColor: colors.line },
  main: { flex: 1, gap: 1 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.ink2 },
  rowSub: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C' },
  bodyText: { fontFamily: fonts.body, fontSize: 13.5, lineHeight: 20, color: '#45698C', marginBottom: 12 },
  formBlock: { paddingHorizontal: 13, paddingVertical: 11, gap: 8 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: '#fff', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingHorizontal: 16 },
  chipActive: { borderWidth: 1, borderColor: 'transparent', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingHorizontal: 16, shadowColor: colors.brand, shadowOpacity: 0.22, shadowRadius: 6, shadowOffset: { width: 0, height: 4 }, elevation: 3 },
  chipPressed: { transform: [{ scale: 0.97 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: colors.ink2 },
  chipTextActive: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#fff' },
  obNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', backgroundColor: colors.surface2, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, padding: 12, marginBottom: 12 },
  obNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  hint: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.muted, marginBottom: 10 },
  returnLine: { fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C', marginBottom: 12 },
  price: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  successCard: { flexDirection: 'row', gap: 11, alignItems: 'center', backgroundColor: '#E7F6EC', borderWidth: 1, borderColor: '#BBE7C8', borderRadius: radius.card, padding: 14, marginBottom: 12 },
  tickCircle: { width: 32, height: 32, borderRadius: 16, backgroundColor: '#DCFCE7', alignItems: 'center', justifyContent: 'center' },
  successCardText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: 14, lineHeight: 20, color: '#14532D' },
  pendingRow: { flexDirection: 'row', gap: 9, alignItems: 'flex-start', marginTop: 4 },
  checkLink: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brand, marginTop: 2 },
  foot: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 12 },
  backLink: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 6, minWidth: 84 },
  backLinkText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  primaryOuter: { flex: 1, marginBottom: 12 },
  primaryBtn: { minHeight: 52, borderRadius: 13, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 16, overflow: 'hidden' },
  ghostBtn: { minHeight: 52, borderRadius: 13, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center', paddingHorizontal: 16 },
  ghostText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
  btnBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  btnDisabled: { opacity: 0.55 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
});
