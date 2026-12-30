// Handoff Queue — web handoffs.html hu-bahu: card par naam, Open
// badge, reason chip + intezaar chip, baat-cheet thread, jawab
// likhkar Send, phir Resolve — AI phir se sambhale. Shabd web
// i18n.py ke English (app default English); jo key mobile i18n me
// hai wahi use hui hai. Data asal mobile API se, nakli kuch nahi.
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import {
  ActivityIndicator,
  Linking,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiRequest } from '../../api/client';
import { formatPhone } from '../../phone';
import { displayName, useActionError } from '../../components/ActionUi';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  Ini,
  LoadingCard,
  LoadMoreButton,
  PageTitle,
  relTime,
  ScreenScroll,
  dateInTz,
  timeParts,
} from '../../components/DataUi';
import { useSession } from '../../auth/session';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { useI18n } from '../../i18n';
import { dedupeById, useVisibleCount } from '../../listHelpers';
import { colors, fonts, radius } from '../../theme';

// Backend field naam thode alag ho sakte hain — sab optional,
// jo aaye wahi dikhega, crash kabhi nahi (coordinator merge par
// pakka naam mila dega).
export interface HandoffMessage {
  id?: number | string;
  body?: string | null;
  text?: string | null;
  direction?: string | null; // in | out
  from?: string | null; // customer | ai | owner ...
  sender?: string | null;
  failed?: boolean | null;
  status?: string | null;
  created_at?: string | null;
  when?: string | null;
}

export interface HandoffItem {
  id: number;
  customer_name?: string | null;
  customer_phone?: string | null;
  phone?: string | null;
  reason?: string | null;
  status?: string | null;
  summary?: string | null;
  last_message?: string | null;
  wait_minutes?: number | null;
  messages?: HandoffMessage[] | null;
  created_at?: string | null;
  updated_at?: string | null;
}

interface HandoffsData {
  items?: HandoffItem[];
  handoffs?: HandoffItem[];
  total?: number;
  open_count?: number;
}

interface HandoffDetail extends HandoffItem {
  handoff?: HandoffItem;
}

export function HandoffsScreen() {
  const { t } = useI18n();
  const q = useQuery({
    queryKey: ['handoffs'],
    queryFn: () => apiRequest<HandoffsData>('/handoffs'),
  });
  const items = dedupeById(q.data?.items ?? q.data?.handoffs ?? []);
  // Audit3-D: backend poori list deta hai — pehle 30, phir
  // "Aur dikhao" (poori list ek saath render nahi hogi).
  const visible = useVisibleCount(30);
  const { shown: shownItems, hasMore: hasMoreItems } =
    visible.slice(items);
  const openCount =
    q.data?.open_count ??
    items.filter((h) => !h.status || h.status === 'open' || h.status === 'pending')
      .length;

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle
        title={t('more.handoffs')}
        sub={t('hf.sub')}
      />
      {q.data ? (
        <Text style={styles.openLine}>
          {t('hf.open_count', { n: String(openCount) })}
        </Text>
      ) : null}
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? (
        <ErrorCard onRetry={() => void q.refetch()} />
      ) : null}
      {q.data && items.length === 0 ? (
        <EmptyCard big={t('hf.empty')} sub={t('hf.empty_sub')} />
      ) : null}
      {shownItems.map((h, i) => (
        <FxSlide key={`handoff-${h.id}`} index={i}>
          <HandoffCard item={h} />
        </FxSlide>
      ))}
      <LoadMoreButton hasMore={hasMoreItems} onPress={visible.showMore} />
      <BoldNote>
        {t('hf.note_a')}
        <Text style={styles.bold}>{t('hf.note_b')}</Text>
        {t('hf.note_c')}
      </BoldNote>
    </ScreenScroll>
  );
}


/** NoteLine jaisa, lekin important shabd bold (web <b> wala niyam). */
function BoldNote({ icon = 'information-circle-outline', children }: {
  icon?: keyof typeof Ionicons.glyphMap;
  children: React.ReactNode;
}) {
  return (
    <View style={styles.boldNote}>
      <Ionicons name={icon} size={18} color={colors.muted} />
      <Text style={styles.boldNoteText}>{children}</Text>
    </View>
  );
}

function waitChip(
  item: HandoffItem,
  t: (k: string, v?: Record<string, string>) => string,
): { label: string; red: boolean } | null {
  let mins = item.wait_minutes ?? null;
  if (mins === null && item.created_at) {
    mins = Math.floor((Date.now() - new Date(item.created_at).getTime()) / 60000);
  }
  if (mins === null || Number.isNaN(mins)) return null;
  if (mins >= 120)
    return { label: t('hf.wait_h', { n: String(Math.floor(mins / 60)) }), red: true };
  if (mins >= 30) return { label: t('hf.wait_m', { n: String(mins) }), red: false };
  return null;
}

function HandoffCard({ item }: { item: HandoffItem }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [expanded, setExpanded] = useState(false);
  const [reply, setReply] = useState('');
  const [sendState, setSendState] = useState<FxButtonState>('idle');
  const [resolveState, setResolveState] = useState<FxButtonState>('idle');
  const [confirmResolve, setConfirmResolve] = useState(false);
  const lock = useRef(false);

  const name = displayName(item.customer_name ?? 'Customer');
  const phone = (item.customer_phone ?? item.phone ?? '').replace(/\D/g, '');
  const wait = waitChip(item, t);
  const isOpen = !item.status || item.status === 'open' || item.status === 'pending';
  const { state } = useSession();
  const tz = state.status === 'signedIn' ? state.business?.timezone : undefined;

  // Thread list me aaye to wahi; na aaye to card khulne par detail
  // endpoint se asal baat-cheet aayegi.
  const detailQ = useQuery({
    queryKey: ['handoff', item.id],
    queryFn: () => apiRequest<HandoffDetail>(`/handoffs/${item.id}`),
    enabled: expanded && !item.messages?.length,
  });
  const messages =
    item.messages?.length
      ? item.messages
      : (detailQ.data?.messages ?? detailQ.data?.handoff?.messages ?? []);

  function refreshAll() {
    void qc.invalidateQueries({ queryKey: ['handoffs'] });
    void qc.invalidateQueries({ queryKey: ['handoff', item.id] });
    void qc.invalidateQueries({ queryKey: ['home'] });
    void qc.invalidateQueries({ queryKey: ['notifications'] });
  }

  async function sendReply() {
    const message = reply.trim();
    if (!message || lock.current || !isOpen) return;
    lock.current = true;
    setSendState('busy');
    try {
      await apiRequest(`/handoffs/${item.id}/reply`, {
        method: 'POST',
        body: { message },
      });
      setSendState('success');
      setReply('');
      showToast(t('hf.sent'));
      refreshAll();
      setTimeout(() => setSendState('idle'), 1500);
    } catch (e) {
      setSendState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  async function resolve() {
    if (lock.current || !isOpen) return;
    lock.current = true;
    setResolveState('busy');
    try {
      await apiRequest(`/handoffs/${item.id}/resolve`, {
        method: 'POST',
        body: {},
      });
      setResolveState('success');
      showToast(t('hf.resolved_toast'), 'success');
      refreshAll();
      setTimeout(() => setResolveState('idle'), 1500);
    } catch (e) {
      setResolveState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  const busy = sendState !== 'idle' || resolveState !== 'idle';

  return (
    <View style={styles.card}>
      <View style={styles.top}>
        <Ini name={name} />
        <View style={styles.who}>
          <Text style={styles.name}>{name}</Text>
          <Text style={styles.sub}>
            {item.created_at
              ? `${relTime(item.created_at, t)} · ${dateInTz(item.created_at, tz)} ${timeParts(item.created_at, tz).hm} ${timeParts(item.created_at, tz).ampm}`
              : formatPhone(item.customer_phone ?? item.phone)}
          </Text>
          {phone && item.created_at ? (
            <Text style={styles.sub}>{formatPhone(item.customer_phone ?? item.phone)}</Text>
          ) : null}
        </View>
        <Badge
          kind={isOpen ? 'hot' : 'ok'}
          label={
            isOpen
              ? t('hf.open')
              : item.status === 'resolved' || item.status === 'closed'
                ? t('hf.resolved')
                : t('audit.unknown')
          }
        />
      </View>

      {item.reason || wait || item.summary ? (
        <View style={styles.chipRow}>
          {item.reason ? (
            <View style={styles.reasonChip}>
              <Text style={styles.reasonText}>{item.reason}</Text>
            </View>
          ) : null}
          {wait ? (
            <View style={[styles.waitChip, wait.red && styles.waitRed]}>
              <Ionicons
                name="time-outline"
                size={13}
                color={wait.red ? '#DC2626' : '#B45309'}
              />
              <Text style={[styles.waitText, wait.red && styles.waitTextRed]}>
                {wait.label}
              </Text>
            </View>
          ) : null}
        </View>
      ) : null}
      {item.summary ? <Text style={styles.summary}>{item.summary}</Text> : null}
      {!expanded && item.last_message ? (
        <Text style={styles.lastMsg} numberOfLines={2}>
          “{item.last_message}”
        </Text>
      ) : null}

      <Pressable
        onPress={() => setExpanded((v) => !v)}
          hitSlop={6}
        accessibilityRole="button"
        accessibilityLabel={expanded ? t('hf.hide') : t('hf.view')}
        accessibilityState={{ expanded }}
        style={({ pressed }) => [styles.expandBtn, pressed && styles.pressed]}
      >
        <Ionicons
          name={expanded ? 'chevron-up' : 'chatbubbles-outline'}
          size={17}
          color={colors.brandDeep}
        />
        <Text style={styles.expandText}>
          {expanded ? t('hf.hide') : t('hf.view')}
        </Text>
      </Pressable>

      {expanded ? (
        <View style={styles.thread}>
          {detailQ.isPending && !messages.length ? (
            <View style={styles.threadLoading}>
              <ActivityIndicator color={colors.brand} />
              <Text style={styles.sub}>{t('common.loading')}</Text>
            </View>
          ) : detailQ.isError && !messages.length ? (
            <View style={styles.threadLoading}>
              <Text style={styles.sub}>{t('app.load_error')}</Text>
              <Pressable
                onPress={() => void detailQ.refetch()}
                accessibilityRole="button"
                accessibilityLabel={t('app.retry')}
                hitSlop={6}
                style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
              >
                <Text style={styles.expandText}>{t('app.retry')}</Text>
              </Pressable>
            </View>
          ) : messages.length === 0 ? (
            <Text style={styles.sub}>{t('hf.no_msgs')}</Text>
          ) : (
            messages.map((m, i) => <Bubble key={m.id ?? i} msg={m} />)
          )}
        </View>
      ) : null}

      {phone ? (
        <View style={styles.contactRow}>
          <FxButton
            variant="spotlight"
            onPress={() => void Linking.openURL(`https://wa.me/${phone}`)}
            accessibilityLabel={t('leads.open_whatsapp')}
            outerStyle={styles.contactOuter}
            style={styles.contactBtn}
          >
            <Ionicons name="logo-whatsapp" size={18} color="#075E54" />
            <Text style={styles.contactText}>{t('leads.open_whatsapp')}</Text>
          </FxButton>
          <FxButton
            variant="press3d"
            onPress={() => void Linking.openURL(`tel:+${phone}`)}
            accessibilityLabel={t('bookings.call')}
            outerStyle={styles.contactOuter}
            style={styles.contactBtn}
          >
            <Ionicons name="call-outline" size={18} color={colors.brandDeep} />
            <Text style={styles.contactText}>{t('bookings.call')}</Text>
          </FxButton>
        </View>
      ) : null}

      {isOpen ? (
        <>
      <Text style={styles.replyLabel}>{t('hf.reply')}</Text>
      <TextInput
        value={reply}
        onChangeText={setReply}
        placeholder={t('hf.reply_ph')}
        placeholderTextColor={colors.faint}
        multiline
        maxLength={2000}
        editable={!busy}
        accessibilityLabel={t('hf.reply')}
        style={styles.replyInput}
      />
      <View style={styles.actionRow}>
        <FxButton
          variant="morph"
          state={sendState}
          disabled={!reply.trim() || resolveState !== 'idle'}
          onPress={() => void sendReply()}
          accessibilityLabel={t('hf.send')}
          outerStyle={styles.sendOuter}
          style={styles.primaryBtn}
          background={
            <Gradient
              colors={reply.trim() ? GRADIENTS.primary : ['#B9CBDC', '#9FB6CC']}
              style={styles.btnBg}
            />
          }
          busyContent={
            <>
              <ActivityIndicator size="small" color="#fff" />
              <Text style={styles.primaryText}>{t('hf.sending')}</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={21} color="#15803D" />
              <Text style={styles.successText}>{t('hf.sent')}</Text>
            </>
          }
        >
          <Ionicons name="send" size={17} color="#fff" />
          <Text style={styles.primaryText}>{t('hf.send')}</Text>
        </FxButton>
      </View>
      <FxButton
        variant="confirm"
        state={resolveState}
        disabled={sendState !== 'idle'}
        onPress={() => setConfirmResolve(true)}
        accessibilityLabel={t('hf.resolve')}
        style={styles.resolveBtn}
        busyContent={
          <>
            <ActivityIndicator size="small" color={colors.brandDeep} />
            <Text style={styles.resolveText}>{t('hf.resolve')}</Text>
          </>
        }
        successContent={
          <>
            <Ionicons name="checkmark-circle" size={21} color="#15803D" />
            <Text style={styles.successText}>{t('hf.resolved')}</Text>
          </>
        }
      >
        <Ionicons name="checkmark-done-outline" size={19} color={colors.brandDeep} />
        <Text style={styles.resolveText}>{t('hf.resolve')}</Text>
      </FxButton>

        </>
      ) : null}
      <ConfirmPopup
        visible={confirmResolve}
        title={t('hf.sure')}
        message={t('hf.resolve_q')}
        confirmLabel={t('common.confirm_yes')}
        cancelLabel={t('common.confirm_no')}
        busy={resolveState === 'busy'}
        onConfirm={() => {
          setConfirmResolve(false);
          void resolve();
        }}
        onCancel={() => setConfirmResolve(false)}
      />
    </View>
  );
}

function Bubble({ msg }: { msg: HandoffMessage }) {
  const { t } = useI18n();
  const { state } = useSession();
  const tz = state.status === 'signedIn' ? state.business?.timezone : undefined;
  const fromRaw = (msg.from ?? msg.sender ?? '').toLowerCase();
  const mine =
    msg.direction === 'out' ||
    fromRaw === 'ai' ||
    fromRaw === 'owner' ||
    fromRaw === 'admin' ||
    fromRaw === 'bot' ||
    fromRaw === 'you';
  const who =
    fromRaw === 'owner' || fromRaw === 'admin' || fromRaw === 'you'
      ? t('hf.you')
      : mine
        ? t('hf.ai')
        : t('hf.customer');
  const failed = !!msg.failed || msg.status === 'failed';
  const when = msg.when
    ? msg.when
    : msg.created_at
      ? `${timeParts(msg.created_at, tz).hm} ${timeParts(msg.created_at, tz).ampm}`
      : '';
  return (
    <View style={[styles.bubbleWrap, mine && styles.bubbleWrapMine]}>
      <View style={[styles.bubble, mine ? styles.bubbleMine : styles.bubbleTheirs]}>
        <Text style={[styles.bubbleWho, mine && styles.bubbleWhoMine]}>{who}</Text>
        <Text style={[styles.bubbleBody, mine && styles.bubbleBodyMine]}>
          {msg.body ?? msg.text ?? ''}
        </Text>
        {failed ? (
          <View style={styles.failRow}>
            <Badge kind="bad" label={t('hf.failed')} />
          </View>
        ) : null}
        {when ? (
          <Text style={[styles.bubbleWhen, mine && styles.bubbleWhenMine]}>
            {when}
          </Text>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  openLine: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#45698C' },
  card: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 16,
    gap: 11,
  },
  top: { flexDirection: 'row', alignItems: 'center', gap: 11 },
  who: { flex: 1 },
  name: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  sub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 7 },
  reasonChip: {
    backgroundColor: colors.accentSoft,
    borderRadius: 999,
    paddingVertical: 4,
    paddingHorizontal: 10,
  },
  reasonText: { fontFamily: fonts.bodyBold, fontSize: 12, color: colors.brandInk },
  waitChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    backgroundColor: '#FEF3D8',
    borderRadius: 999,
    paddingVertical: 4,
    paddingHorizontal: 10,
  },
  waitRed: { backgroundColor: '#FDECEC' },
  waitText: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#B45309' },
  waitTextRed: { color: '#DC2626' },
  summary: { fontFamily: fonts.body, fontSize: 14, lineHeight: 20, color: colors.ink2 },
  lastMsg: {
    fontFamily: fonts.body,
    fontSize: 14,
    lineHeight: 20,
    color: '#45698C',
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
    overflow: 'hidden',
  },
  expandBtn: {
    paddingVertical: 9,
    paddingHorizontal: 13,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    minHeight: 44,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  expandText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  thread: {
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
    gap: 8,
  },
  threadLoading: { alignItems: 'center', gap: 8, paddingVertical: 8 },
  retryBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  bubbleWrap: { flexDirection: 'row' },
  bubbleWrapMine: { justifyContent: 'flex-end' },
  bubble: {
    maxWidth: '86%',
    borderRadius: 14,
    paddingVertical: 9,
    paddingHorizontal: 12,
    gap: 2,
  },
  bubbleTheirs: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.line,
    borderBottomLeftRadius: 4,
  },
  bubbleMine: { backgroundColor: colors.brand, borderBottomRightRadius: 4 },
  bubbleWho: {
    fontFamily: fonts.bodyBold,
    fontSize: 10.5,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: colors.muted,
  },
  bubbleWhoMine: { color: '#BFDBFE' },
  bubbleBody: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 20, color: colors.ink2 },
  bubbleBodyMine: { color: '#fff' },
  bubbleWhen: { fontFamily: fonts.body, fontSize: 11, color: colors.faint, textAlign: 'right' },
  bubbleWhenMine: { color: '#BFDBFE' },
  failRow: { flexDirection: 'row', marginTop: 5 },
  contactRow: { flexDirection: 'row', gap: 8 },
  contactOuter: { flex: 1, borderRadius: 12 },
  contactBtn: {
    minHeight: 42,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  contactText: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brandInk },
  replyLabel: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.brandInk },
  replyInput: {
    minHeight: 56,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    backgroundColor: '#fff',
    paddingHorizontal: 12,
    paddingVertical: 9,
    fontFamily: fonts.body,
    fontSize: 15,
    color: colors.ink2,
    textAlignVertical: 'top',
  },
  actionRow: { flexDirection: 'row' },
  sendOuter: {
    flex: 1,
    borderRadius: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.25,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  primaryBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  btnBg: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: '#15803D' },
  resolveBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  resolveText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
});
