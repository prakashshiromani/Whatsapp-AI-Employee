// Bookings — web bookings.html jaisa: upar din wale chips (Prakash
// ka faisla 27 Dec: strip hamesha aaj se shuru, kul 7 din, pichhli
// date ek bhi nahi; chip ke upar kone par web jaisa count badge),
// sections
// (Needs update / Upcoming / Earlier), row tap par detail.
// Detail me poora phone number, Call (tel:) aur WhatsApp (wa.me)
// asal linking. Complete/Change time/Cancel/No-show/Undo Step 4 ke
// write action hain — yahan fake button nahi, saaf note line hai.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import {
  Linking,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import { api, type BookingItem } from '../api/client';
import { queryKeys } from '../cache/queryClient';
import {
  Badge,
  bookingBadgeKind,
  EmptyCard,
  ErrorCard,
  Ini,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  ScreenScroll,
  SectionHead,
  timeParts,
} from '../components/DataUi';
import { FxButton } from '../components/FxButton';
import { Gradient, GRADIENTS } from '../components/Gradient';
import { useI18n } from '../i18n';
import { colors, fonts, radius } from '../theme';
import { BookingRow } from './HomeScreen';

const DAY_KEYS = ['day.sun', 'day.mon', 'day.tue', 'day.wed', 'day.thu', 'day.fri', 'day.sat'];

function isoDay(offset: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

export function BookingsScreen({
  onOpenBooking,
}: {
  onOpenBooking: (booking: BookingItem) => void;
}) {
  const { t } = useI18n();
  const [sel, setSel] = useState(isoDay(0));
  const q = useQuery({
    queryKey: queryKeys.bookings(sel),
    queryFn: () => api.bookings(sel),
  });
  const items = q.data?.items ?? [];
  const isToday = sel === isoDay(0);

  const sections = useMemo(() => {
    if (!isToday) return [{ key: 'all', title: '', items }];
    const now = Date.now();
    const needs = items.filter(
      (b) => b.status === 'confirmed' && new Date(b.starts_at).getTime() < now,
    );
    const upcoming = items.filter(
      (b) => b.status === 'confirmed' && new Date(b.starts_at).getTime() >= now,
    );
    const earlier = items.filter((b) => b.status !== 'confirmed');
    return [
      { key: 'needs', title: t('bookings.needs_update'), items: needs },
      { key: 'upcoming', title: t('bookings.upcoming'), items: upcoming },
      { key: 'earlier', title: t('bookings.earlier'), items: earlier },
    ].filter((s) => s.items.length > 0);
  }, [items, isToday, t]);

  // Aaj se 7 din — pehla chip Today, pichhli date kabhi nahi.
  const chips = Array.from({ length: 7 }, (_, i) => i);
  const dayCounts = new Map(
    (q.data?.day_counts ?? []).map((d) => [d.date, d.count]),
  );

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <View style={styles.headRow}>
        <PageTitle title={t('nav.bookings')} />
        {isToday && q.data ? (
          <View style={styles.todayPill}>
            <Text style={styles.todayPillText}>
              {t('bookings.today_count', { count: String(q.data.total) })}
            </Text>
          </View>
        ) : null}
      </View>
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.strip}
      >
        {chips.map((offset) => {
          const day = isoDay(offset);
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
            </>
          );
          const count = dayCounts.get(day) ?? 0;
          return (
            <Pressable
              key={day}
              onPress={() => setSel(day)}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              accessibilityLabel={
                count > 0 ? `${day}, ${count} ${t('app.bookings_word')}` : day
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
                {/* Web .bk-chip-count: upar daahine kone par badge,
                    active chip par safed badge neele akshar ke saath */}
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
      </ScrollView>

      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <EmptyCard
          big={t('bookings.empty_big', { singular: t('app.booking_word') })}
          sub={t('bookings.empty_sub', { singular: t('app.booking_word') })}
        />
      ) : null}
      {sections.map((sec) => (
        <View key={sec.key}>
          {sec.title ? <SectionHead title={sec.title} count={sec.items.length} /> : null}
          {sec.key === 'needs' ? (
            <Text style={styles.secSub}>{t('bookings.needs_update_sub')}</Text>
          ) : null}
          <View style={styles.rows}>
            {sec.items.map((b, i) => (
              <BookingRow
                key={b.id}
                booking={b}
                last={i === sec.items.length - 1}
                onPress={() => onOpenBooking(b)}
              />
            ))}
          </View>
        </View>
      ))}
      <NoteLine text={t('app.actions_next_step')} />
      <NoteLine icon="information-circle-outline" text={t('bookings.cancel_note')} />
    </ScreenScroll>
  );
}

export function BookingDetailScreen({ bookingId }: { bookingId: number }) {
  const { t } = useI18n();
  const q = useQuery({
    queryKey: queryKeys.booking(bookingId),
    queryFn: () => api.booking(bookingId),
  });
  const b = q.data;
  const phone = b?.customer_phone.replace(/[^\d]/g, '') ?? '';

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      {!b && q.isPending ? <LoadingCard /> : null}
      {!b && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {b ? (
        <>
          <View style={styles.detailHead}>
            <Ini name={b.customer_name} size={52} />
            <View style={styles.detailWho}>
              <Text style={styles.detailName}>{b.customer_name}</Text>
              <Text style={styles.detailSub}>
                {timeParts(b.starts_at).hm} {timeParts(b.starts_at).ampm} ·{' '}
                {b.service_name}
              </Text>
            </View>
            <Badge
              kind={bookingBadgeKind(b.status)}
              label={t(`bookings.status_${b.status}`)}
            />
          </View>
          <View style={styles.rows}>
            <DetailRow label={t('bookings.appointment_id')} value={String(b.id)} />
            <DetailRow label={t('bookings.customer')} value={b.customer_name} />
            <DetailRow label={t('app.phone')} value={b.customer_phone} />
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
              last
            />
          </View>
          {/* Tap ripple style (FAROS reel): lehar button ke andar hi */}
          <View style={styles.contactRow}>
            <FxButton
              variant="tap"
              onPress={() => void Linking.openURL(`https://wa.me/${phone}`)}
              accessibilityLabel={t('bookings.whatsapp_open')}
              outerStyle={styles.contactOuter}
              style={styles.contactBtn}
            >
              <Ionicons name="logo-whatsapp" size={19} color="#075E54" />
              <Text style={styles.contactText}>{t('bookings.whatsapp_open')}</Text>
            </FxButton>
            <FxButton
              variant="tap"
              onPress={() => void Linking.openURL(`tel:+${phone}`)}
              accessibilityLabel={t('bookings.call')}
              outerStyle={styles.contactOuter}
              style={styles.contactBtn}
            >
              <Ionicons name="call-outline" size={19} color={colors.brandDeep} />
              <Text style={styles.contactText}>{t('bookings.call')}</Text>
            </FxButton>
          </View>
          <NoteLine text={t('app.actions_next_step')} />
        </>
      ) : null}
    </ScreenScroll>
  );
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
  headRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  todayPill: {
    backgroundColor: colors.accentSoft,
    borderRadius: 999,
    paddingVertical: 4,
    paddingHorizontal: 11,
    marginTop: 4,
  },
  todayPillText: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandDeep },
  strip: { gap: 8, paddingTop: 8, paddingBottom: 4, paddingHorizontal: 4 },
  chipWrap: { position: 'relative' },
  chip: {
    width: 56,
    minHeight: 62,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 2,
    paddingVertical: 8,
  },
  chipOff: {
    backgroundColor: '#fff',
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
  },
  chipDow: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: '#45698C' },
  chipNum: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  chipTextOn: { color: '#fff' },
  // Web .bk-chip-count hu-bahu: top -6, right -4, min 19x19,
  // radius 999, brand bg, safed 11 bold, 2px surface-2 border.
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
  secSub: { fontFamily: fonts.body, fontSize: 12.5, color: '#B45309', marginBottom: 8 },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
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
  contactRow: { flexDirection: 'row', gap: 10 },
  contactOuter: { flex: 1 },
  contactBtn: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  contactText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
});
