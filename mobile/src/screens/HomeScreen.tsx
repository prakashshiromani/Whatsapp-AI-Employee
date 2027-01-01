// Today — web home.html jaisa: 3 stat card, alert line, docs strip,
// Change price / Add document shortcut, week collection chart,
// aaj ki bookings (4 + See all), cost strip, price note.
// Data cache-first hai: purana turant, fresh peeche se.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { api, type BookingItem } from '../api/client';
import { queryKeys } from '../cache/queryClient';
import {
  Badge,
  bookingBadgeKind,
  EmptyCard,
  ErrorCard,
  FxSlide,
  Ini,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  ScreenScroll,
  SectionHead,
  timeParts,
} from '../components/DataUi';
import { displayName } from '../components/ActionUi';
import { FxButton, type FxButtonState } from '../components/FxButton';
import { Gradient, GRADIENTS } from '../components/Gradient';
import { categoryWords, useI18n } from '../i18n';
import { useSession } from '../auth/session';
import { colors, fonts, radius } from '../theme';

const DAY_KEYS = ['day.mon', 'day.tue', 'day.wed', 'day.thu', 'day.fri', 'day.sat', 'day.sun'];

export function HomeScreen({
  onOpenTab,
  onOpenMore,
  onOpenBooking,
}: {
  onOpenTab: (tab: string) => void;
  onOpenMore: (titleKey: string) => void;
  onOpenBooking: (booking: BookingItem) => void;
}) {
  const { t, lang } = useI18n();
  const { state } = useSession();
  const q = useQuery({ queryKey: queryKeys.home, queryFn: api.home });
  const data = q.data;
  const today = data?.today;
  const biz = state.status === 'signedIn' ? state.business : null;
  const isOwner = state.status === 'signedIn' && state.role === 'owner';
  const cat = categoryWords(data?.business_type ?? biz?.business_type ?? biz?.type, lang);
  const tz = data?.timezone ?? biz?.timezone;
  const todayBookings = data?.today_bookings ?? [];
  const shown = todayBookings.slice(0, 4);
  const moreCount = todayBookings.length - shown.length;
  const weekMax = Math.max(1, ...(data?.week_chart ?? []).map((d) => d.amount_inr));
  const delta = today?.bookings_delta_vs_yesterday ?? null;

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle title={t('home.title')} />
      {!data && q.isPending ? <LoadingCard /> : null}
      {!data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {data && today ? (
        <>
          <FxSlide index={0}>
            <View style={styles.stats}>
              <StatCard
                icon="calendar-outline"
                tint="#15803D"
                bg="#E7F6EC"
                value={today.bookings_count}
                label={t('home.today_action', { action: cat.one })}
                sub={
                  (delta === null
                    ? t('audit.unknown')
                    : delta === 0
                      ? t('home.delta_same')
                      : t('report.delta_yesterday', {
                          delta: `${delta > 0 ? '+' : ''}${delta}`,
                        })) +
                  (today.cancelled_today
                    ? ` · ${t('home.cancelled_line', { n: String(today.cancelled_today) })}`
                    : '')
                }
                onPress={() => onOpenTab('Bookings')}
              />
              <StatCard
                icon="time-outline"
                tint="#B45309"
                bg="#FEF3D8"
                value={today.pending_approvals}
                label={t('home.pending_approval')}
                sub={today.pending_approvals ? t('home.decision_needed') : t('home.no_pending')}
                onPress={() => onOpenTab('Approvals')}
              />
              <StatCard
                icon="flame-outline"
                tint="#C2410C"
                bg="#FDEADD"
                value={today.hot_leads}
                label={t('home.hot_lead')}
                sub={today.hot_leads ? t('home.ready_to_call') : t('home.no_hot_yet')}
                onPress={() => onOpenTab('Leads')}
              />
            </View>
          </FxSlide>

          {today.pending_approvals > 0 ? (
            <Pressable
              onPress={() => onOpenTab('Approvals')}
              hitSlop={6}
              accessibilityRole="button"
              style={({ pressed }) => [styles.alert, pressed && styles.pressed]}
            >
              <Text style={styles.alertText}>
                {t('home.alert_approval', { n: String(today.pending_approvals) })} ›
              </Text>
            </Pressable>
          ) : null}
          {/* Failed wali ek hi orange alert-line (Prakash 2026-12-27:
              web ki duplicate note line app me nahi). Tap par web
              /dashboard/chat ki tarah Test Chat khulta hai, resend
              button wahi hai. Count asal failed_jobs, 0 ho to nahi. */}
          {isOwner && (today.failed_jobs ?? 0) > 0 ? (
            <Pressable
              onPress={() => onOpenMore('more.test_chat')}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel={t('home.alert_failed', {
                n: String(today.failed_jobs),
              })}
              style={({ pressed }) => [styles.alert, pressed && styles.pressed]}
            >
              <Text style={styles.alertText}>
                {t('home.alert_failed', { n: String(today.failed_jobs) })} ›
              </Text>
            </Pressable>
          ) : null}

          {/* Documents + price badlav owner ke shortcut hain;
              team ko Today par sirf roz ka kaam dikhega. */}
          {isOwner ? (
          <FxSlide index={1}>
            <Pressable
              onPress={() => onOpenMore('more.documents')}
              accessibilityRole="button"
              accessibilityLabel={t('more.documents')}
              style={({ pressed }) => [styles.strip, pressed && styles.pressed]}
            >
              <View style={styles.setIc}>
                <Ionicons name="document-text-outline" size={20} color={colors.brand} />
              </View>
              <View style={styles.stripMain}>
                <Text style={styles.stripTitle}>{t('more.documents')}</Text>
                <Text style={styles.stripSub}>
                  {(today.docs_ready ?? 0) > 0
                    ? `${today.docs_ready} ${t('home.docs_ready')}`
                    : ''}
                  {(today.docs_ready ?? 0) > 0 && (today.docs_processing ?? 0) > 0
                    ? ' · '
                    : ''}
                  {(today.docs_processing ?? 0) > 0
                    ? `${today.docs_processing} ${t('home.docs_reading')}`
                    : ''}
                  {today.docs_ready === 0 && today.docs_processing === 0 ? t('home.no_docs') : ''}
                  {today.docs_stuck ? t('home.docs_stuck') : ''}
                </Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.muted} />
            </Pressable>
            <View style={styles.shortcuts}>
              {/* Elastic press style (FAROS reel) */}
              <FxButton
                variant="elastic"
                onPress={() => onOpenMore('nav.services')}
                accessibilityLabel={t('home.change_price')}
                outerStyle={styles.shortcutOuter}
                style={styles.shortcut}
              >
                <View style={styles.setIc}>
                  <Ionicons name="pricetag-outline" size={20} color={colors.brand} />
                </View>
                <Text style={styles.stripTitle}>{t('home.change_price')}</Text>
                <Text style={styles.stripSub}>{cat.services}</Text>
              </FxButton>
              {/* Elastic press style (FAROS reel) */}
              <FxButton
                variant="magnetic"
                onPress={() => onOpenMore('more.documents')}
                accessibilityLabel={t('home.add_document')}
                outerStyle={styles.shortcutOuter}
                style={styles.shortcut}
              >
                <View style={styles.setIc}>
                  <Ionicons name="cloud-upload-outline" size={20} color={colors.brand} />
                </View>
                <Text style={styles.stripTitle}>{t('home.add_document')}</Text>
                <Text style={styles.stripSub}>{t('home.upload_pdf')}</Text>
              </FxButton>
            </View>
          </FxSlide>
          ) : null}

          <FxSlide index={2}>
            {/* Poora collection card tap par Report khulta hai
                (Prakash, 27 Dec) — wahi screen jo More ke Report
                aur See report se khulti hai. Tap ripple se dabne
                ka pata chalta hai. */}
            <FxButton
              variant="tap"
              onPress={isOwner ? () => onOpenMore('more.report') : () => undefined}
              accessibilityLabel={t('home.week_collection')}
              style={styles.panel}
            >
              <View style={styles.panelHead}>
                <Text style={styles.panelTitle}>{t('home.week_collection')}</Text>
                <Text style={styles.panelAmt}>
                  {money(today.week_collection_inr)}
                </Text>
              </View>
              <View style={styles.chart}>
                {(data.week_chart ?? []).map((day, i) => (
                  <View key={day.date} style={styles.chartCol}>
                    <Text style={styles.chartVal}>
                      {day.amount_inr ? money(day.amount_inr) : ''}
                    </Text>
                    <View style={styles.barWrap}>
                      <View
                        style={[
                          styles.bar,
                          {
                            height: day.amount_inr
                              ? Math.max(6, (day.amount_inr / weekMax) * 72)
                              : 2,
                            backgroundColor: day.amount_inr
                              ? day.is_today
                                ? colors.brand
                                : colors.accent
                              : colors.lineStrong,
                          },
                        ]}
                      />
                    </View>
                    <Text style={[styles.chartDay, day.is_today && styles.chartToday]}>
                      {day.is_today
                        ? t('report.today_short')
                        : t(DAY_KEYS[(new Date(`${day.date}T12:00:00`).getDay() + 6) % 7] ?? DAY_KEYS[i])}
                    </Text>
                  </View>
                ))}
              </View>
            </FxButton>
          </FxSlide>

          <SectionHead
            title={t('home.today_action_list', { action: cat.list })}
            count={todayBookings.length}
            right={t('home.see_all')}
            onRight={() => onOpenTab('Bookings')}
          />
          {shown.length ? (
            <View style={styles.rows}>
              {shown.map((b, i) => (
                <BookingRow
                  key={b.id}
                  booking={b}
                  last={i === shown.length - 1 && moreCount <= 0}
                  onPress={() => onOpenBooking(b)}
                  timeZone={tz}
                />
              ))}
              {moreCount > 0 ? (
                <FxButton
                  variant="roll"
                  onPress={() => onOpenTab('Bookings')}
                  accessibilityLabel={t('home.see_all')}
                  style={styles.moreRow}
                >
                  <Text style={styles.moreText}>
                    {t('home.more_today', {
                      n: String(moreCount),
                      action: cat.list,
                    })}
                  </Text>
                  <Text style={styles.moreGo}>{t('home.see_all')} ›</Text>
                </FxButton>
              ) : null}
            </View>
          ) : (
            <EmptyCard
              big={t('home.no_action_today', { action: cat.one })}
              sub={t('home.no_action_hint', { action: cat.one })}
            />
          )}

          {isOwner ? (
          <>
          <View style={styles.costStrip}>
            <Ionicons name="flash-outline" size={20} color={colors.brand} />
            <View style={styles.costMain}>
              <Text style={styles.costText}>
                {t('home.cost_today')}:{' '}
                <Text style={styles.bold}>{money(today.ai_cost_today_inr)}</Text>
              </Text>
              <Text style={styles.stripSub}>
                {(today.conversations_today ?? 0) > 0
                  ? `${t('home.cost_per', { amt: money(today.per_conversation_inr).replace('₹', '') })} · ${t('home.cost_7d')}: ${money(today.ai_cost_7d_inr)}`
                  : t('home.no_conversations')}
              </Text>
            </View>
            <Pressable
              onPress={() => onOpenMore('more.report')}
              accessibilityRole="button"
              hitSlop={10}
            >
              <Text style={styles.moreGo}>{t('home.see_report')}</Text>
            </Pressable>
          </View>
          <NoteLine
            icon="document-text-outline"
            text={`${t('home.price_note_bold')}${t('home.price_note_post', { item: cat.services })}`}
          />
          </>
          ) : null}
        </>
      ) : null}
    </ScreenScroll>
  );
}

function StatCard({
  icon,
  tint,
  bg,
  value,
  label,
  sub,
  onPress,
}: {
  icon: keyof typeof Ionicons.glyphMap;
  tint: string;
  bg: string;
  value: number;
  label: string;
  sub: string;
  onPress: () => void;
}) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={`${label}: ${value}`}
      style={({ pressed }) => [styles.stat, pressed && styles.pressed]}
    >
      <View style={styles.statTop}>
        <View style={[styles.statIc, { backgroundColor: bg }]}>
          <Ionicons name={icon} size={16} color={tint} />
        </View>
        <Text style={styles.statValue}>{value}</Text>
      </View>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={[styles.statSub, { color: tint }]} numberOfLines={2}>
        {sub}
      </Text>
    </Pressable>
  );
}

export function BookingRow({
  booking,
  last,
  onPress,
  onDone,
  doneState,
  onMenu,
  timeZone,
}: {
  booking: BookingItem;
  last?: boolean;
  onPress: () => void;
  /** Bookings screen par row se direct Done (web screenshot jaisa).
      Home par nahi diya jata, wahan row sirf detail kholti hai. */
  onDone?: () => void;
  doneState?: FxButtonState;
  onMenu?: () => void;
  timeZone?: string | null;
}) {
  const { t } = useI18n();
  const { hm, ampm } = timeParts(booking.starts_at, timeZone);
  const name = displayName(booking.customer_name);
  const canAct = booking.status === 'confirmed' && !!onDone;
  // Bookings page wali row (onMenu diya gaya) do-tier professional
  // layout: upar time + avatar + naam, neeche ek saaf line me
  // status + price + ID aur dahine Done pill. Har row ki unchai
  // barabar, price/ID kabhi dusri line me nahi girta.
  const rich = !!onMenu;
  const mins = Math.max(
    0,
    Math.round(
      (new Date(booking.ends_at).getTime() -
        new Date(booking.starts_at).getTime()) /
        60000,
    ),
  );
  const meta = (
    <>
      <Badge
        kind={bookingBadgeKind(booking.status)}
        label={
          ['confirmed', 'completed', 'cancelled', 'no_show'].includes(booking.status)
            ? t(`bookings.status_${booking.status}`)
            : t('audit.unknown')
        }
      />
      <Text style={styles.price}>{money(booking.price_inr)}</Text>
      <Text style={styles.idText}>ID {booking.id}</Text>
      {booking.discount_inr ? (
        <View style={styles.discChip}>
          <Text style={styles.discText}>
            {t('bookings.discount_chip', {
              amt: String(booking.discount_inr),
            })}
          </Text>
        </View>
      ) : null}
    </>
  );
  const doneBtn = canAct ? (
    <FxButton
      variant="confirm"
      ripple
      state={doneState ?? 'idle'}
      onPress={onDone}
      accessibilityLabel={`${t('bookings.done')} — ${name}`}
      style={styles.doneBtn}
      background={<Gradient colors={GRADIENTS.primary} style={styles.doneBg} />}
      successContent={
        <>
          <Ionicons name="checkmark" size={18} color="#15803D" />
          <Text style={styles.doneSuccessText}>{t('bookings.done')}</Text>
        </>
      }
    >
      <Ionicons name="checkmark" size={16} color="#fff" />
      <Text style={styles.doneText}>{t('bookings.done')}</Text>
    </FxButton>
  ) : null;
  // Terminal booking par Reschedule/Cancel/No-show menu nahi
  // (audit 16) — sirf confirmed par hi menu.
  const menuBtn = onMenu && booking.status === 'confirmed' ? (
    <Pressable
      onPress={onMenu}
      accessibilityRole="button"
      accessibilityLabel={t('bookings.more_actions')}
      hitSlop={10}
      style={({ pressed }) => [styles.menuBtn, pressed && styles.pressed]}
    >
      <Ionicons name="ellipsis-horizontal" size={20} color="#45698C" />
    </Pressable>
  ) : null;

  if (rich) {
    return (
      <Pressable
        onPress={onPress}
        accessibilityRole="button"
        accessibilityLabel={`${hm} ${ampm}, ${name}, ${booking.service_name}`}
        style={({ pressed }) => [
          styles.rowRich,
          !last && styles.rowBorder,
          booking.status === 'cancelled' && styles.cancelled,
          pressed && styles.pressed,
        ]}
      >
        <View style={styles.rowTop}>
          <View style={styles.timeBox}>
            <Text
              style={[
                styles.timeHm,
                booking.status === 'cancelled' && styles.timeStrike,
              ]}
            >
              {hm}
            </Text>
            <Text style={styles.timeAmpm}>{ampm}</Text>
            {mins > 0 ? <Text style={styles.timeDur}>{mins}m</Text> : null}
          </View>
          <View style={styles.vline} />
          <View style={styles.avatarRing}>
            <Ini name={booking.customer_name} size={40} />
          </View>
          <View style={styles.who}>
            <Text style={styles.whoName} numberOfLines={1}>
              {name}
            </Text>
            <Text style={styles.whoSub} numberOfLines={1}>
              {booking.service_name}
              {booking.staff_name ? ` · ${booking.staff_name}` : ''}
            </Text>
          </View>
          {menuBtn}
        </View>
        <View style={styles.rowBottom}>
          <View style={styles.metaRowRich}>{meta}</View>
          {doneBtn ??
            (booking.status === 'completed' ? (
              <View style={styles.doneCircle}>
                <Ionicons name="checkmark" size={17} color="#15803D" />
              </View>
            ) : (
              <View style={styles.doneSpacer} />
            ))}
        </View>
      </Pressable>
    );
  }

  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={`${hm} ${ampm}, ${name}, ${booking.service_name}`}
      style={({ pressed }) => [
        styles.row,
        !last && styles.rowBorder,
        booking.status === 'cancelled' && styles.cancelled,
        pressed && styles.pressed,
      ]}
    >
      <View style={styles.timeBox}>
        <Text
          style={[
            styles.timeHm,
            booking.status === 'cancelled' && styles.timeStrike,
          ]}
        >
          {hm}
        </Text>
        <Text style={styles.timeAmpm}>{ampm}</Text>
      </View>
      <View style={styles.vline} />
      <Ini name={booking.customer_name} />
      <View style={styles.who}>
        <Text style={styles.whoName} numberOfLines={1}>
          {name}
        </Text>
        <Text style={styles.whoSub} numberOfLines={1}>
          {booking.service_name}
          {booking.staff_name ? ` · ${booking.staff_name}` : ''}
        </Text>
        <View style={styles.metaRow}>{meta}</View>
      </View>
      {doneBtn}
      {menuBtn}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  stats: { flexDirection: 'row', gap: 10 },
  stat: {
    flex: 1,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 12,
    gap: 3,
    minHeight: 104,
  },
  statTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  statIc: {
    width: 30,
    height: 30,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
  },
  statValue: { fontFamily: fonts.bodyBold, fontSize: 24, color: colors.brandInk },
  statLabel: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: '#45698C' },
  statSub: { fontFamily: fonts.bodySemi, fontSize: 11.5, lineHeight: 15 },
  alert: {
    minHeight: 43,
    justifyContent: 'center',
    backgroundColor: '#FFF7E6',
    borderWidth: 1.5,
    borderColor: '#F2D5A0',
    borderRadius: 12,
    paddingHorizontal: 13,
    paddingVertical: 9,
  },
  alertText: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#92400E' },
  strip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
    marginBottom: 10,
  },
  setIc: {
    width: 38,
    height: 38,
    borderRadius: 11,
    backgroundColor: colors.accentSoft,
    alignItems: 'center',
    justifyContent: 'center',
  },
  stripMain: { flex: 1 },
  stripTitle: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandInk },
  stripSub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  shortcuts: { flexDirection: 'row', gap: 10 },
  shortcutOuter: { flex: 1 },
  shortcut: {
    flex: 1,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 12,
    gap: 5,
  },
  panel: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 16,
  },
  panelHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  panelTitle: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  panelAmt: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brand },
  chart: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 14 },
  chartCol: { flex: 1, alignItems: 'center', gap: 5 },
  chartVal: { fontFamily: fonts.bodySemi, fontSize: 10, color: '#45698C', height: 14 },
  barWrap: { height: 76, justifyContent: 'flex-end' },
  bar: { width: 20, borderRadius: 5 },
  chartDay: { fontFamily: fonts.bodySemi, fontSize: 11, color: '#45698C' },
  chartToday: { color: colors.brand, fontFamily: fonts.bodyBold },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 13, minHeight: 76 },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  cancelled: { backgroundColor: '#F8FAFC' }, // cancelled: halka bg, opacity nahi
  timeBox: { width: 46, alignItems: 'center' },
  timeHm: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  timeAmpm: { fontFamily: fonts.bodySemi, fontSize: 10.5, color: '#45698C' },
  vline: { width: 1, alignSelf: 'stretch', backgroundColor: colors.line },
  who: { flex: 1 },
  whoName: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  whoSub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  moreRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    padding: 14,
    minHeight: 48,
  },
  moreText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#45698C' },
  moreGo: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brand },
  costStrip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
  },
  costMain: { flex: 1 },
  costText: { fontFamily: fonts.body, fontSize: 13.5, color: colors.brandInk },
  bold: { fontFamily: fonts.bodyBold },
  pressed: { backgroundColor: colors.accentSoft },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginTop: 5,
    flexWrap: 'wrap',
  },
  price: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brandInk },
  idText: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: colors.faint },
  timeStrike: { textDecorationLine: 'line-through', color: '#45698C' },
  // Done: FAROS Confirm pill — bada chaukor dabba nahi, gol pill
  // jo safalta par sikud kar tick me morph hota hai.
  doneBtn: {
    width: 88,
    height: 44,
    borderRadius: 999,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
    overflow: 'hidden',
    shadowColor: '#1D7FE0',
    shadowOpacity: 0.28,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 3 },
    elevation: 3,
  },
  doneCircle: {
    width: 34,
    height: 34,
    borderRadius: 17,
    backgroundColor: '#E7F6EC',
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 27,
  },
  doneSpacer: { width: 88 },
  rowRich: { paddingHorizontal: 14, paddingVertical: 12, minHeight: 106, gap: 9 },
  rowTop: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  rowBottom: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
    marginLeft: 59,
    minHeight: 42,
  },
  metaRowRich: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    flexWrap: 'nowrap',
    flexShrink: 1,
  },
  avatarRing: {
    borderRadius: 999,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    padding: 2,
    backgroundColor: '#fff',
  },
  timeDur: { fontFamily: fonts.bodySemi, fontSize: 10, color: colors.faint, marginTop: 1 },
  doneBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  doneText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: '#fff' },
  doneSuccessText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  discChip: {
    backgroundColor: '#E7F6EC',
    borderRadius: 999,
    paddingVertical: 3,
    paddingHorizontal: 8,
  },
  discText: { fontFamily: fonts.bodyBold, fontSize: 11, color: '#15803D' },
  menuBtn: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
});
