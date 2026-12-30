// Bookings — web bookings.html se match + Step 4 write action.
// Strip aaj se shuru kul 7 din (Prakash ka faisla, peeche ki date
// strip me nahi), aakhir me calendar chip: web ki tarah koi bhi
// date (peeche/aage) chun sakte ho, us din ki asal bookings aati
// hain. Row par direct Done button + ... menu (Change time /
// Cancel / No-show), detail me Mark complete + reschedule +
// Cancel/No-show. Undo banner web jaisa 15 minute wala.
import { Ionicons } from '@expo/vector-icons';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Linking,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import { api, type BookingItem } from '../api/client';
import { formatPhone } from '../phone';
import { queryKeys } from '../cache/queryClient';
import {
  ActionSheet,
  displayName,
  refreshAfterAction,
  useActionError,
} from '../components/ActionUi';
import {
  Badge,
  bookingBadgeKind,
  EmptyCard,
  ErrorCard,
  Ini,
  LoadingCard,
  LoadMoreButton,
  money,
  dateInTz,
  todayInTz,
  tzParts,
  PageTitle,
  ScreenScroll,
  SectionHead,
  timeParts,
} from '../components/DataUi';
import { DateTimeField } from '../components/DateTimeField';
import { FxButton, type FxButtonState } from '../components/FxButton';
import { Gradient, GRADIENTS } from '../components/Gradient';
import { useToast } from '../components/Toast';
import { categoryWords, useI18n, type Lang } from '../i18n';
import { dedupeById } from '../listHelpers';
import { useSession } from '../auth/session';
import { colors, fonts, radius } from '../theme';
import { BookingRow } from './HomeScreen';

const DAY_KEYS = ['day.sun', 'day.mon', 'day.tue', 'day.wed', 'day.thu', 'day.fri', 'day.sat'];

function isoOf(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function isoDay(offset: number, timeZone?: string | null): string {
  // Aaj business timezone se (audit 30), phone timezone se nahi.
  const today = todayInTz(timeZone);
  const d = new Date(`${today}T12:00:00`);
  d.setDate(d.getDate() + offset);
  return isoOf(d);
}
// Booking ka samay picker me business wall-time jaisa dikhe:
// local Date jiske fields timezone wale hain.
function wallDate(iso: string, timeZone?: string | null): Date {
  const p = tzParts(iso, timeZone);
  if (!p) return new Date(iso);
  const [y, m, d] = p.date.split('-').map(Number);
  return new Date(y, (m ?? 1) - 1, d ?? 1, p.hour, p.minute);
}

/** "Monday, 28 December" — web heading ke neeche wali line jaisi. */
function dayLabel(iso: string, lang: Lang): string {
  const d = new Date(`${iso}T12:00:00`);
  const locale = lang === 'hindi' ? 'hi-IN' : 'en-IN';
  return d.toLocaleDateString(locale, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  });
}

type ConfirmKind = 'cancel' | 'no_show' | null;

export function BookingsScreen({
  onOpenBooking,
}: {
  onOpenBooking: (booking: BookingItem) => void;
}) {
  const { t, lang } = useI18n();
  const { state } = useSession();
  const biz = state.status === 'signedIn' ? state.business : null;
  const tz = biz?.timezone;
  const cat = categoryWords(biz?.business_type ?? biz?.type, lang);
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [sel, setSel] = useState(() => isoDay(0, tz));
  const selTouched = useRef(false);
  // Business timezone der se aaye to aaj wala din usi se set ho,
  // lekin owner ne din khud chuna ho to uska din na badle.
  useEffect(() => {
    if (!selTouched.current && tz) setSel(isoDay(0, tz));
  }, [tz]);
  const pickDay = (iso: string) => {
    selTouched.current = true;
    setSel(iso);
  };
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [menuFor, setMenuFor] = useState<BookingItem | null>(null);
  const [confirm, setConfirm] = useState<{
    kind: ConfirmKind;
    booking: BookingItem;
  } | null>(null);
  const [doneStates, setDoneStates] = useState<Record<number, FxButtonState>>({});
  const [undoId, setUndoId] = useState<number | null>(null);
  const [undoBusy, setUndoBusy] = useState(false);

  const q = useInfiniteQuery({
    queryKey: queryKeys.bookings(sel),
    queryFn: ({ pageParam }) => api.bookings(sel, undefined, 50, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) =>
      last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
  });
  const pages = q.data?.pages ?? [];
  const items = dedupeById(pages.flatMap((pg) => pg.items ?? [])); // Audit3-D duplicate key band
  const isToday = sel === isoDay(0, tz);

  const sections = useMemo(() => {
    if (!isToday) return [{ key: 'all', title: '', items }];
    const now = Date.now();
    // Web niyam: time + duration + 15 minute grace beetne par hi
    // "Update chahiye" — chal rahi booking needs me nahi ghusegi.
    const needs = items.filter(
      (b) =>
        b.status === 'confirmed' &&
        new Date(b.ends_at).getTime() + 15 * 60000 < now,
    );
    const upcoming = items.filter(
      (b) =>
        b.status === 'confirmed' &&
        new Date(b.ends_at).getTime() + 15 * 60000 >= now,
    );
    const earlier = items.filter((b) => b.status !== 'confirmed');
    return [
      { key: 'needs', title: t('bookings.needs_update'), items: needs },
      { key: 'upcoming', title: t('bookings.upcoming'), items: upcoming },
      { key: 'earlier', title: t('bookings.earlier'), items: earlier },
    ].filter((s) => s.items.length > 0);
  }, [items, isToday, t]);

  const chips = Array.from({ length: 7 }, (_, i) => i);
  const dayCounts = new Map(
    (pages[0]?.day_counts ?? []).map((d) => [d.date, d.count]),
  );
  const total = pages[0]?.total ?? items.length;
  const countWord = total === 1 ? cat.one : cat.list;

  async function doDone(b: BookingItem) {
    if (doneStates[b.id] === 'busy' || doneStates[b.id] === 'success') return;
    setDoneStates((s) => ({ ...s, [b.id]: 'busy' }));
    try {
      await api.bookingStatus(b.id, 'completed');
      setDoneStates((s) => ({ ...s, [b.id]: 'success' }));
      setUndoId(b.id);
      showToast(t('app.booking_completed'), 'success');
      setTimeout(() => setDoneStates((s) => ({ ...s, [b.id]: 'idle' })), 1600);
    } catch (e) {
      setDoneStates((s) => ({ ...s, [b.id]: 'idle' }));
      showToast(actionError(e), 'error');
    }
    refreshAfterAction(qc);
  }

  const statusBusy = useRef(false);
  async function doStatus(b: BookingItem, status: 'cancelled' | 'no_show') {
    if (statusBusy.current || b.status !== 'confirmed') return;
    statusBusy.current = true;
    try {
      await api.bookingStatus(b.id, status);
      showToast(
        t(status === 'cancelled' ? 'app.booking_cancelled' : 'app.booking_no_show'),
        'pop',
      );
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      statusBusy.current = false;
    }
    refreshAfterAction(qc);
  }

  async function doUndo() {
    if (undoId === null || undoBusy) return;
    setUndoBusy(true);
    try {
      await api.bookingUndoComplete(undoId);
      setUndoId(null);
      showToast(t('app.booking_undo'), 'pop');
    } catch (e) {
      showToast(actionError(e), 'error');
      setUndoId(null);
    }
    setUndoBusy(false);
    refreshAfterAction(qc);
  }

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle
        title={cat.list}
        sub={
          q.data
            ? `${dayLabel(sel, lang)} · ${total} ${countWord}`
            : dayLabel(sel, lang)
        }
      />
      <View style={styles.strip}>
        {chips.map((offset) => {
          const day = isoDay(offset, tz);
          const d = new Date(`${day}T12:00:00`);
          const active = day === sel;
          const chip = (
            <>
              <Text style={[styles.chipDow, active && styles.chipTextOn]}>
                {offset === 0 ? t('common.today') : t(DAY_KEYS[d.getDay()])}
              </Text>
              <Text style={[styles.chipNum, active && styles.chipTextOn]}>
                {d.getDate()}
              </Text>
              {offset === 0 ? <View style={styles.todayDot} /> : null}
            </>
          );
          const count = dayCounts.get(day) ?? 0;
          return (
            <Pressable
              key={day}
              hitSlop={6}
              style={styles.chipPress}
              onPress={() => pickDay(day)}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              accessibilityLabel={
                count > 0 ? `${day}, ${count} ${cat.list}` : day
              }
            >
              <View style={styles.chipWrap}>
                {active ? (
                  <Gradient colors={GRADIENTS.primary} style={styles.chip}>
                    {chip}
                  </Gradient>
                ) : (
                  <View style={[styles.chip, styles.chipOff]}>{chip}</View>
                )}
                {count > 0 ? (
                  <View
                    style={[styles.chipCount, active && styles.chipCountOn]}
                    pointerEvents="none"
                  >
                    <Text
                      style={[
                        styles.chipCountText,
                        active && styles.chipCountTextOn,
                      ]}
                    >
                      {count}
                    </Text>
                  </View>
                ) : null}
              </View>
            </Pressable>
          );
        })}
        <Pressable
          onPress={() => setCalendarOpen(true)}
          hitSlop={6}
          accessibilityRole="button"
          accessibilityLabel={t('bookings.pick_day')}
        >
          <View style={[styles.chip, styles.chipOff, styles.calChip]}>
            <Ionicons name="calendar-outline" size={22} color={colors.brand} />
          </View>
        </Pressable>
      </View>

      {undoId !== null ? (
        <View style={styles.undoBanner}>
          <Ionicons name="checkmark-circle" size={19} color="#15803D" />
          <Text style={styles.undoText}>{t('bookings.undo_done')}</Text>
          <Pressable
            onPress={() => void doUndo()}
            hitSlop={6}
            disabled={undoBusy}
            accessibilityRole="button"
            accessibilityLabel={t('bookings.undo')}
            style={({ pressed }) => [styles.undoBtn, pressed && styles.pressed]}
          >
            <Text style={styles.undoBtnText}>{t('bookings.undo')}</Text>
          </Pressable>
        </View>
      ) : null}

      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <EmptyCard
          big={t('bookings.empty_big', { singular: cat.one })}
          sub={t('bookings.empty_sub', { singular: cat.one })}
        />
      ) : null}
      {sections.map((sec) => (
        <View key={sec.key}>
          {sec.title ? (
            <SectionHead title={sec.title} count={sec.items.length} />
          ) : !isToday && items.length ? (
            <SectionHead title={dayLabel(sel, lang)} count={total} />
          ) : null}
          {sec.key === 'needs' ? (
            <Text style={styles.secSub}>{t('bookings.needs_update_sub')}</Text>
          ) : null}
          <View style={styles.rows}>
            {sec.items.map((b, i) => (
              <BookingRow
                key={`booking-${b.id}`}
                booking={b}
                last={i === sec.items.length - 1}
                onPress={() => onOpenBooking(b)}
                onDone={() => void doDone(b)}
                doneState={doneStates[b.id] ?? 'idle'}
                onMenu={() => setMenuFor(b)}
                timeZone={tz}
              />
            ))}
          </View>
        </View>
      ))}
      <LoadMoreButton
        hasMore={!!q.hasNextPage}
        busy={q.isFetchingNextPage}
        onPress={() => void q.fetchNextPage()}
      />
      <CancelNote text={t('bookings.cancel_note')} />

      <CalendarModal
        visible={calendarOpen}
        selected={sel}
        onClose={() => setCalendarOpen(false)}
        onPick={(iso) => {
          pickDay(iso);
          setCalendarOpen(false);
        }}
      />
      <ActionSheet
        visible={menuFor !== null && menuFor.status === 'confirmed'}
        title={menuFor ? displayName(menuFor.customer_name) : ''}
        cancelLabel={t('common.close')}
        onClose={() => setMenuFor(null)}
        options={
          menuFor
            ? [
                {
                  label: t('bookings.reschedule'),
                  icon: 'time-outline',
                  onPress: () => onOpenBooking(menuFor),
                },
                {
                  label: t('bookings.cancel'),
                  icon: 'close-circle-outline',
                  danger: true,
                  onPress: () => setConfirm({ kind: 'cancel', booking: menuFor }),
                },
                {
                  label: t('bookings.no_show'),
                  icon: 'person-outline',
                  danger: true,
                  onPress: () => setConfirm({ kind: 'no_show', booking: menuFor }),
                },
              ]
            : []
        }
      />
      <ActionSheet
        visible={confirm !== null}
        title={
          confirm?.kind === 'cancel'
            ? t('bookings.confirm_cancel_q', { singular: cat.one })
            : t('bookings.confirm_noshow_q', { singular: cat.one })
        }
        cancelLabel={t('bookings.confirm_keep_btn')}
        onClose={() => setConfirm(null)}
        options={
          confirm
            ? [
                {
                  label:
                    confirm.kind === 'cancel'
                      ? t('bookings.confirm_cancel_btn')
                      : t('common.confirm_yes'),
                  danger: true,
                  onPress: () =>
                    void doStatus(
                      confirm.booking,
                      confirm.kind === 'cancel' ? 'cancelled' : 'no_show',
                    ),
                },
              ]
            : []
        }
      />
    </ScreenScroll>
  );
}


/** Cancel wali note — latki line nahi, halka sa card. */
function CancelNote({ text }: { text: string }) {
  return (
    <View style={styles.noteCard}>
      <View style={styles.noteIc}>
        <Ionicons name="information-circle-outline" size={17} color={colors.brandDeep} />
      </View>
      <Text style={styles.noteText}>{text}</Text>
    </View>
  );
}

/** Bina dependency wala calendar: web input[type=date] jaisa
 *  behaviour — peeche/aage koi bhi date, mahina badal sakte ho. */
function CalendarModal({
  visible,
  selected,
  onClose,
  onPick,
}: {
  visible: boolean;
  selected: string;
  onClose: () => void;
  onPick: (iso: string) => void;
}) {
  const { t, lang } = useI18n();
  const selDate = new Date(`${selected}T12:00:00`);
  const [view, setView] = useState({
    y: selDate.getFullYear(),
    m: selDate.getMonth(),
  });
  const first = new Date(view.y, view.m, 1);
  const startBlank = (first.getDay() + 6) % 7;
  const daysInMonth = new Date(view.y, view.m + 1, 0).getDate();
  const cells: (string | null)[] = [
    ...Array.from({ length: startBlank }, () => null),
    ...Array.from({ length: daysInMonth }, (_, i) =>
      isoOf(new Date(view.y, view.m, i + 1)),
    ),
  ];
  const monthName = first.toLocaleDateString(
    lang === 'hindi' ? 'hi-IN' : 'en-IN',
    { month: 'long', year: 'numeric' },
  );
  const todayIso = todayInTz();
  const move = (delta: number) => {
    const d = new Date(view.y, view.m + delta, 1);
    setView({ y: d.getFullYear(), m: d.getMonth() });
  };
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.backdrop} onPress={onClose}>
        <Pressable style={styles.calSheet} onPress={() => undefined}>
          <View style={styles.calHead}>
            <Pressable
              onPress={() => move(-1)}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel={t('audit.prev_month')}
              style={styles.calNav}
            >
              <Ionicons name="chevron-back" size={22} color={colors.brandDeep} />
            </Pressable>
            <Text style={styles.calTitle}>{monthName}</Text>
            <Pressable
              onPress={() => move(1)}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel={t('audit.next_month')}
              style={styles.calNav}
            >
              <Ionicons name="chevron-forward" size={22} color={colors.brandDeep} />
            </Pressable>
          </View>
          <View style={styles.calGrid}>
            {['day.mon', 'day.tue', 'day.wed', 'day.thu', 'day.fri', 'day.sat', 'day.sun'].map(
              (k) => (
                <Text
                  key={k}
                  style={[styles.calDow, k === 'day.sun' && styles.calSunday]}
                >
                  {t(k)}
                </Text>
              ),
            )}
            {cells.map((iso, i) =>
              iso === null ? (
                <View key={`b${i}`} style={styles.calCell} />
              ) : (
                <Pressable
                  key={iso}
                  onPress={() => onPick(iso)}
                  hitSlop={{ top: 4, bottom: 4 }}
                  accessibilityRole="button"
                  accessibilityLabel={iso}
                  accessibilityState={{ selected: iso === selected }}
                  style={styles.calCell}
                >
                  {iso === selected ? (
                    <Gradient colors={GRADIENTS.primary} style={styles.calDayOn}>
                      <Text style={styles.calDayTextOn}>{Number(iso.slice(8))}</Text>
                    </Gradient>
                  ) : (
                    <View style={[styles.calDay, iso === todayIso && styles.calToday]}>
                      <Text
                        style={[
                          styles.calDayText,
                          // Web calendar jaisa: Sunday ki date laal.
                          new Date(`${iso}T12:00:00`).getDay() === 0 &&
                            styles.calSunday,
                        ]}
                      >
                        {Number(iso.slice(8))}
                      </Text>
                    </View>
                  )}
                </Pressable>
              ),
            )}
          </View>
          <Pressable
            onPress={onClose}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={t('common.close')}
            style={({ pressed }) => [styles.calClose, pressed && styles.pressed]}
          >
            <Text style={styles.calCloseText}>{t('common.close')}</Text>
          </Pressable>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

export function BookingDetailScreen({ bookingId }: { bookingId: number }) {
  const { t, lang } = useI18n();
  const { state } = useSession();
  const biz = state.status === 'signedIn' ? state.business : null;
  const tz = biz?.timezone;
  const cat = categoryWords(biz?.business_type ?? biz?.type, lang);
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [completeState, setCompleteState] = useState<FxButtonState>('idle');
  const [confirm, setConfirm] = useState<ConfirmKind>(null);
  const [newDate, setNewDate] = useState<Date | null>(null);
  const [newTime, setNewTime] = useState<Date | null>(null);
  const [rsState, setRsState] = useState<FxButtonState>('idle');

  const q = useQuery({
    queryKey: queryKeys.booking(bookingId),
    queryFn: () => api.booking(bookingId),
  });
  const b = q.data;
  const phone = (b?.customer_phone ?? '').replace(/[^\d]/g, '');
  const canAct = b?.status === 'confirmed';

  async function doComplete() {
    if (!b || completeState !== 'idle') return;
    setCompleteState('busy');
    try {
      await api.bookingStatus(b.id, 'completed');
      setCompleteState('success');
      showToast(t('app.booking_completed'), 'success');
      setTimeout(() => setCompleteState('idle'), 1600);
    } catch (e) {
      setCompleteState('idle');
      showToast(actionError(e), 'error');
    }
    refreshAfterAction(qc);
  }

  const detailBusy = useRef(false);
  async function doUndo() {
    if (!b || detailBusy.current) return;
    detailBusy.current = true;
    try {
      await api.bookingUndoComplete(b.id);
      showToast(t('app.booking_undo'), 'pop');
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      detailBusy.current = false;
    }
    refreshAfterAction(qc);
  }

  async function doStatus(status: 'cancelled' | 'no_show') {
    if (!b || detailBusy.current || b.status !== 'confirmed') return;
    detailBusy.current = true;
    try {
      await api.bookingStatus(b.id, status);
      showToast(
        t(status === 'cancelled' ? 'app.booking_cancelled' : 'app.booking_no_show'),
        'pop',
      );
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      detailBusy.current = false;
    }
    refreshAfterAction(qc);
  }

  async function doReschedule() {
    if (!b || rsState !== 'idle' || b.status !== 'confirmed') return;
    // Picker se chuna din/samaj; na chuna ho to booking wala hi
    // din/samaj (noop backend khud bata dega).
    const cur = wallDate(b.starts_at, tz);
    const date = isoOf(newDate ?? cur);
    const at = newTime ?? cur;
    const time = `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
    setRsState('busy');
    try {
      const res = await api.bookingReschedule(b.id, date, time);
      setRsState('success');
      showToast(
        t(res.noop ? 'app.booking_same_time' : 'app.booking_rescheduled'),
        'success',
      );
      setTimeout(() => setRsState('idle'), 1600);
    } catch (e) {
      setRsState('idle');
      showToast(actionError(e), 'error');
    }
    refreshAfterAction(qc);
  }

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      {!b && q.isPending ? <LoadingCard /> : null}
      {!b && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {b ? (
        <>
          <View style={styles.detailHead}>
            <Ini name={b.customer_name} size={52} />
            <View style={styles.detailWho}>
              <Text style={styles.detailName}>{displayName(b.customer_name)}</Text>
              <Text style={styles.detailSub}>
                {dateInTz(b.starts_at, tz, lang === 'hindi' ? 'hi-IN' : 'en-IN')}{' '}
                · {timeParts(b.starts_at, tz).hm} {timeParts(b.starts_at, tz).ampm} ·{' '}
                {b.service_name}
              </Text>
            </View>
            <Badge
              kind={bookingBadgeKind(b.status)}
              label={
                ['confirmed', 'completed', 'cancelled', 'no_show'].includes(b.status)
                  ? t(`bookings.status_${b.status}`)
                  : t('audit.unknown')
              }
            />
          </View>
          <View style={styles.rows}>
            <DetailRow label={t('bookings.appointment_id')} value={String(b.id)} />
            <DetailRow label={t('bookings.customer')} value={displayName(b.customer_name)} />
            <DetailRow label={t('app.phone')} value={formatPhone(b.customer_phone)} />
            <DetailRow label={t('bookings.service')} value={b.service_name} />
            <DetailRow label={t('bookings.staff')} value={b.staff_name ?? '—'} />
            <DetailRow
              label={t('bookings.price')}
              value={
                money(b.price_inr) +
                (b.discount_inr
                  ? ` · ${t('bookings.discount_chip', { amt: String(b.discount_inr) })}`
                  : '')
              }
            />
            {b.reminder && b.status === 'confirmed' ? (
              <DetailRow
                label={t('audit.reminder')}
                value={reminderText(b.reminder, t)}
                last
              />
            ) : null}
          </View>
          {phone ? (
          <View style={styles.contactRow}>
            <FxButton
              variant="spotlight"
              onPress={() => void Linking.openURL(`https://wa.me/${phone}`)}
              accessibilityLabel={t('bookings.whatsapp_open')}
              outerStyle={styles.contactOuter}
              style={styles.contactBtn}
            >
              <Ionicons name="logo-whatsapp" size={19} color="#075E54" />
              <Text style={styles.contactText}>{t('bookings.whatsapp_open')}</Text>
            </FxButton>
            <FxButton
              variant="press3d"
              onPress={() => void Linking.openURL(`tel:+${phone}`)}
              accessibilityLabel={t('bookings.call')}
              outerStyle={styles.contactOuter}
              style={styles.contactBtn}
            >
              <Ionicons name="call-outline" size={19} color={colors.brandDeep} />
              <Text style={styles.contactText}>{t('bookings.call')}</Text>
            </FxButton>
          </View>
          ) : null}

          {canAct ? (
            <>
              <FxButton
                variant="confirm"
                state={completeState}
                onPress={() => void doComplete()}
                accessibilityLabel={t('bookings.complete')}
                style={styles.primaryBtn}
                background={
                  <Gradient colors={GRADIENTS.primary} style={styles.doneBg} />
                }
                successContent={
                  <>
                    <Ionicons name="checkmark" size={19} color="#15803D" />
                    <Text style={styles.primarySuccessText}>{t('bookings.done')}</Text>
                  </>
                }
              >
                <Ionicons name="checkmark-circle-outline" size={19} color="#fff" />
                <Text style={styles.primaryText}>{t('bookings.complete')}</Text>
              </FxButton>

              <View style={styles.rsCard}>
                <Text style={styles.rsTitle}>{t('bookings.reschedule')}</Text>
                <View style={styles.rsRow}>
                  <View style={styles.rsField}>
                    <DateTimeField
                      mode="date"
                      value={newDate ?? wallDate(b.starts_at, tz)}
                      onChange={setNewDate}
                      label={t('bookings.new_day')}
                    />
                  </View>
                  <View style={styles.rsField}>
                    <DateTimeField
                      mode="time"
                      value={newTime ?? wallDate(b.starts_at, tz)}
                      onChange={setNewTime}
                      label={t('bookings.new_time')}
                    />
                  </View>
                </View>
                <FxButton
                  variant="border"
                  state={rsState}
                  onPress={() => void doReschedule()}
                  accessibilityLabel={t('bookings.reschedule')}
                  style={styles.rsBtn}
                  successContent={
                    <>
                      <Ionicons name="checkmark" size={18} color="#15803D" />
                      <Text style={styles.rsSuccessText}>{t('bookings.reschedule')}</Text>
                    </>
                  }
                >
                  <Ionicons name="time-outline" size={18} color={colors.brandDeep} />
                  <Text style={styles.rsBtnText}>{t('bookings.reschedule')}</Text>
                </FxButton>
              </View>

              <View style={styles.dangerRow}>
                <Pressable
                  onPress={() => setConfirm('cancel')}
                  hitSlop={6}
                  accessibilityRole="button"
                  accessibilityLabel={t('bookings.cancel')}
                  style={({ pressed }) => [
                    styles.dangerBtn,
                    pressed && styles.dangerPressed,
                  ]}
                >
                  <Text style={styles.dangerText}>{t('bookings.cancel')}</Text>
                </Pressable>
                <Pressable
                  onPress={() => setConfirm('no_show')}
                  hitSlop={6}
                  accessibilityRole="button"
                  accessibilityLabel={t('bookings.no_show')}
                  style={({ pressed }) => [
                    styles.dangerBtn,
                    pressed && styles.dangerPressed,
                  ]}
                >
                  <Text style={styles.dangerText}>{t('bookings.no_show')}</Text>
                </Pressable>
              </View>
              <CancelNote text={t('bookings.cancel_note')} />
            </>
          ) : b.status === 'completed' ? (
            <View style={styles.undoBanner}>
              <Ionicons name="checkmark-circle" size={19} color="#15803D" />
              <Text style={styles.undoText}>{t('bookings.undo_done')}</Text>
              <Pressable
                onPress={() => void doUndo()}
                hitSlop={6}
                accessibilityRole="button"
                accessibilityLabel={t('bookings.undo')}
                style={({ pressed }) => [styles.undoBtn, pressed && styles.pressed]}
              >
                <Text style={styles.undoBtnText}>{t('bookings.undo')}</Text>
              </Pressable>
            </View>
          ) : null}

          <ActionSheet
            visible={confirm !== null}
            title={
              confirm === 'cancel'
                ? t('bookings.confirm_cancel_q', { singular: cat.one })
                : t('bookings.confirm_noshow_q', { singular: cat.one })
            }
            cancelLabel={t('bookings.confirm_keep_btn')}
            onClose={() => setConfirm(null)}
            options={
              confirm
                ? [
                    {
                      label:
                        confirm === 'cancel'
                          ? t('bookings.confirm_cancel_btn')
                          : t('common.confirm_yes'),
                      danger: true,
                      onPress: () =>
                        void doStatus(confirm === 'cancel' ? 'cancelled' : 'no_show'),
                    },
                  ]
                : []
            }
          />
        </>
      ) : null}
    </ScreenScroll>
  );
}

function reminderText(
  r: NonNullable<BookingItem['reminder']>,
  t: (key: string, vars?: Record<string, string>) => string,
): string {
  if (r.status === 'sent') return t('app.reminder_sent');
  if (r.status === 'awaiting_template') return t('app.reminder_template');
  if (r.status === 'pending' || r.status === 'processing')
    return t('app.reminder_queued');
  if (r.status === 'failed') return t('app.reminder_failed');
  if (r.last_error === 'skip_opt_out') return t('app.reminder_optout');
  if (r.status) return t('app.reminder_skipped');
  if (!r.enabled) return t('app.reminder_off');
  return t('app.reminder_lead', { lead: String(r.lead_hours) });
}

function DetailRow({
  label,
  value,
  last,
}: {
  label: string;
  value: string;
  last?: boolean;
}) {
  return (
    <View style={[styles.detailRow, !last && styles.rowBorder]}>
      <Text style={styles.detailLabel}>{label}</Text>
      <Text style={styles.detailValue}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  // 7 din + calendar ek hi line me fit — kata hua strip nahi.
  strip: { flexDirection: 'row', gap: 6, paddingTop: 10 },
  chipPress: { flex: 1 },
  chipWrap: { position: 'relative' },
  chip: {
    height: 50,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 1,
    paddingVertical: 4,
  },
  chipOff: {
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.line,
  },
  calChip: { width: 46, backgroundColor: colors.surface2 },
  chipDow: {
    fontFamily: fonts.bodySemi,
    fontSize: 10.5,
    letterSpacing: 0.4,
    textTransform: 'uppercase',
    color: '#45698C',
  },
  chipNum: { fontFamily: fonts.bodyBold, fontSize: 16.5, color: colors.brandInk },
  chipTextOn: { color: '#fff' },
  todayDot: {
    width: 5,
    height: 5,
    borderRadius: 3,
    backgroundColor: '#DC2626',
    marginTop: 1,
  },
  chipCount: {
    position: 'absolute',
    top: -6,
    right: -4,
    minWidth: 19,
    height: 19,
    paddingHorizontal: 5,
    borderRadius: 999,
    backgroundColor: colors.brand,
    borderWidth: 2,
    borderColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipCountOn: { backgroundColor: '#fff', borderColor: colors.brand },
  chipCountText: { fontFamily: fonts.bodyBold, fontSize: 11, color: '#fff' },
  chipCountTextOn: { color: colors.brandDeep },
  undoBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: '#fff',
    borderWidth: 1.5,
    borderColor: '#15803D',
    borderRadius: 14,
    paddingVertical: 9,
    paddingHorizontal: 13,
  },
  undoText: {
    flex: 1,
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    color: colors.brandInk,
  },
  undoBtn: {
    minHeight: 44,
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 10,
    backgroundColor: '#E7F6EC',
  },
  undoBtnText: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#15803D' },
  secSub: { fontFamily: fonts.body, fontSize: 12.5, color: '#B45309', marginBottom: 8 },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 18,
    overflow: 'hidden',
    shadowColor: '#14509E',
    shadowOpacity: 0.05,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 3 },
    elevation: 1,
  },
  noteCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 14,
    paddingVertical: 11,
    paddingHorizontal: 13,
  },
  noteIc: {
    width: 30,
    height: 30,
    borderRadius: 15,
    backgroundColor: colors.accentSoft,
    alignItems: 'center',
    justifyContent: 'center',
  },
  noteText: {
    flex: 1,
    fontFamily: fonts.body,
    fontSize: 12.5,
    lineHeight: 18,
    color: '#45698C',
  },
  detailHead: { flexDirection: 'row', alignItems: 'center', gap: 13 },
  detailWho: { flex: 1 },
  detailName: { fontFamily: fonts.heading, fontSize: 22, color: colors.brandInk },
  detailSub: { fontFamily: fonts.body, fontSize: 13.5, color: '#45698C', marginTop: 1 },
  detailRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    gap: 16,
    paddingHorizontal: 16,
    paddingVertical: 13,
    minHeight: 48,
    alignItems: 'center',
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  detailLabel: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#45698C' },
  detailValue: {
    fontFamily: fonts.bodyBold,
    fontSize: 14,
    color: colors.brandInk,
    textAlign: 'right',
    flexShrink: 1,
  },
  contactRow: { flexDirection: 'row', gap: 8 },
  contactOuter: { flex: 1 },
  contactBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  contactText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  primaryBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 14,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 8,
    overflow: 'hidden',
  },
  doneBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#fff' },
  primarySuccessText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#15803D' },
  rsCard: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 16,
    gap: 10,
  },
  rsTitle: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  rsRow: { flexDirection: 'row', gap: 8 },
  rsField: { flex: 1, gap: 5 },
  rsLabel: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: '#45698C' },
  rsInput: {
    minHeight: 44,
    paddingVertical: 9,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    paddingHorizontal: 12,
    fontFamily: fonts.bodyBold,
    fontSize: 15,
    color: colors.brandInk,
    backgroundColor: '#fff',
  },
  rsHint: { fontFamily: fonts.body, fontSize: 12, color: colors.faint },
  rsBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 8,
    overflow: 'hidden',
  },
  rsBtnText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
  rsSuccessText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  dangerRow: { flexDirection: 'row', gap: 8 },
  dangerBtn: {
    flex: 1,
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dangerPressed: { backgroundColor: '#FDECEC' },
  dangerText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#DC2626' },
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(15,42,80,0.45)',
    justifyContent: 'center',
    padding: 20,
  },
  calSheet: { backgroundColor: '#fff', borderRadius: 20, padding: 18, gap: 12 },
  calHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  calNav: {
    width: 44,
    height: 44,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.surface2,
  },
  calTitle: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  calGrid: { flexDirection: 'row', flexWrap: 'wrap' },
  calDow: {
    width: '14.28%',
    textAlign: 'center',
    fontFamily: fonts.bodySemi,
    fontSize: 11.5,
    color: '#45698C',
    paddingVertical: 6,
  },
  calCell: {
    width: '14.28%',
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  calDay: {
    width: 40,
    height: 40,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  calToday: { borderWidth: 1.5, borderColor: colors.brand },
  calDayOn: {
    width: 40,
    height: 40,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  calDayText: { fontFamily: fonts.bodySemi, fontSize: 15, color: colors.brandInk },
  calDayTextOn: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  calSunday: { color: '#DC2626' },
  calClose: {
    minHeight: 43,
    paddingVertical: 9,
    paddingHorizontal: 14,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.line,
    alignItems: 'center',
    justifyContent: 'center',
  },
  calCloseText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#45698C' },
  pressed: { backgroundColor: colors.accentSoft },
});
