// Report — web report.html hu-bahu: period tabs (Aaj / 7 din /
// Mahina), Custom tarikh, 4 stat card (2x2), aane wali bookings
// note, week collection chart, AI Cost panel, top services,
// roz ki bookings chart, live note. Shabd web i18n.py se.
// Data: GET /report?period=... (custom par date_from/date_to).
// Field naam backend se thode alag ho sakte hain — defensive
// normalization neeche hai, asal field list coordinator ko report me.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  Easing,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import { apiRequest } from '../../api/client';
import {
  EmptyCard,
  ErrorCard,
  FxSlide,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  ScreenScroll,
} from '../../components/DataUi';
import { DateTimeField } from '../../components/DateTimeField';
import { FxButton } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useI18n, type Lang } from '../../i18n';
import { colors, fonts, radius } from '../../theme';

type Period = 'today' | 'week' | 'month' | 'custom';
type Dict = Record<Lang, string>;

const L = {
  subtitle: { hinglish: 'Hisaab saaf, bina register khole', english: 'Clear accounts, no register needed', hindi: 'हिसाब साफ़, बिना रजिस्टर खोले' },
  periodToday: { hinglish: 'Aaj', english: 'Today', hindi: 'आज' },
  periodWeek: { hinglish: '7 din', english: '7 days', hindi: '7 दिन' },
  periodMonth: { hinglish: 'Mahina', english: 'Month', hindi: 'महीना' },
  custom: { hinglish: 'Custom tarikh', english: 'Custom', hindi: 'कस्टम' },
  from: { hinglish: 'Shuruaat', english: 'Start', hindi: 'शुरुआत' },
  to: { hinglish: 'Ant', english: 'End', hindi: 'अंत' },
  view: { hinglish: 'Report dekho', english: 'View report', hindi: 'रिपोर्ट देखें' },
  rangeBad: { hinglish: 'Shuru ki tarikh aakhir se pehle rakho', english: 'The start date must be before the end date', hindi: 'शुरू की तारीख़ आख़िर से पहले रखें' },
  complete: { hinglish: 'Complete hui', english: 'Completed', hindi: 'पूरी हुई' },
  remaining: { hinglish: '{n} abhi baki', english: '{n} still pending', hindi: '{n} अभी बाकी' },
  cancelled: { hinglish: '{n} cancel', english: '{n} cancelled', hindi: '{n} रद्द' },
  collection: { hinglish: 'Collection', english: 'Collection', hindi: 'कमाई' },
  newLeads: { hinglish: 'Naye leads', english: 'New leads', hindi: 'नए लीड' },
  hot: { hinglish: '{n} garam hai', english: '{n} hot', hindi: '{n} गर्म है' },
  upcoming: { hinglish: 'Aane wali bookings: {count} · ₹{amt} expected', english: 'Upcoming bookings: {count} · ₹{amt} expected', hindi: 'आने वाली बुकिंग: {count} · ₹{amt} अपेक्षित' },
  upcomingNote: { hinglish: 'Ye paisa Collection me nahi hai — booking ka din aane par judega.', english: 'This money is not in Collection — it joins when the booking day arrives.', hindi: 'यह पैसा Collection में नहीं है — बुकिंग का दिन आने पर जुड़ेगा।' },
  weekCollection: { hinglish: 'Is hafte ka collection', english: "This week's collection", hindi: 'इस हफ़्ते की कमाई' },
  aiCost: { hinglish: 'AI Cost', english: 'AI Cost', hindi: 'AI Cost' },
  aiTodayPre: { hinglish: 'Aaj ka AI kharcha ', english: "Today's AI cost ", hindi: 'आज का AI खर्च ' },
  avgReplyPre: { hinglish: 'Avg jawab time ', english: 'Avg reply time ', hindi: 'औसत जवाब समय ' },
  costMeasuredPre: { hinglish: 'usage_log se measure kiya gaya · 7 din ka kharcha ', english: 'Measured from the usage log · 7-day cost ', hindi: 'usage_log से मापा गया · 7 दिन का खर्च ' },
  topServices: { hinglish: 'Sabse zyada chalne wali services', english: 'Top services', hindi: 'सबसे ज़्यादा चलने वाली सेवाएँ' },
  thisWeek: { hinglish: 'Is hafte', english: 'This week', hindi: 'इस हफ़्ते' },
  svcCollectionWord: { hinglish: 'collection', english: 'collection', hindi: 'कलेक्शन' },
  empty: { hinglish: 'Is samay me koi booking nahi hui', english: 'No bookings in this period', hindi: 'इस समय में कोई बुकिंग नहीं हुई' },
  daily: { hinglish: 'Roz ki {action}', english: 'Daily {action}', hindi: 'रोज़ की {action}' },
  chosenRange: { hinglish: 'chune hue range me', english: 'in the chosen range', hindi: 'चुनी हुई अवधि में' },
  liveNotePre: { hinglish: 'Report live data se banti hai — ', english: 'This report is built from live data — any ', hindi: 'रिपोर्ट लाइव डेटा से बनती है — ' },
  liveNotePost: { hinglish: ' ya kharcha badalte hi nayi report me dikh jata hai.', english: ' or cost change shows up in the next report.', hindi: ' या खर्च बदलते ही नई रिपोर्ट में दिख जाता है।' },
  totalBookings: { hinglish: 'Bookings', english: 'Bookings', hindi: 'बुकिंग' },
} satisfies Record<string, Dict>;

function tr(lang: Lang, d: Dict, vars?: Record<string, string>): string {
  let s = d[lang] ?? d.english;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  return s;
}

// ---- defensive data reading (backend field naam mila liye jayenge) ----
type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): Obj[] =>
  Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') as Obj[] : [];
function pick(o: Obj, keys: string[]): unknown {
  for (const k of keys) if (o[k] !== undefined && o[k] !== null) return o[k];
  return undefined;
}
const num = (v: unknown): number | undefined => {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string') {
    const n = Number(v.replace(/[₹,\s]/g, ''));
    if (Number.isFinite(n) && v.trim() !== '') return n;
  }
  return undefined;
};
const str = (v: unknown): string | undefined =>
  typeof v === 'string' && v.trim() !== '' ? v : typeof v === 'number' ? String(v) : undefined;
/** Number aaye to ₹ format, string aaye to waisa hi (backend display). */
const amtText = (v: unknown): string => {
  const n = num(v);
  if (typeof v === 'string' && /[₹a-zA-Z]/.test(v)) return v;
  return n !== undefined ? money(n) : '—';
};
const plainAmt = (v: unknown): string => amtText(v).replace(/^₹/, '');

interface ChartDay {
  key: string;
  label: string;
  value: number;
  display: string;
  pct: number;
  isToday: boolean;
  showLabel: boolean;
}

function isoOf(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function chartDays(rows: Obj[], valueKeys: string[], moneyVals: boolean): ChartDay[] {
  const values = rows.map((r) => num(pick(r, valueKeys)) ?? 0);
  const max = Math.max(1, ...values);
  return rows.map((r, i) => {
    const value = values[i];
    const pctRaw = num(pick(r, ['pct', 'percent', 'percentage']));
    const dateStr = str(r.date);
    const fromDate = dateStr
      ? new Date(`${dateStr}T12:00:00`).toLocaleDateString('en-IN', {
          day: 'numeric',
          month: 'short',
        })
      : '';
    const label =
      str(pick(r, ['date_label', 'label', 'day_label', 'day', 'name'])) ??
      ([str(r.day_num), str(r.mon)].filter(Boolean).join(' ') || fromDate);
    return {
      key: str(pick(r, ['date', 'id'])) ?? `${label}-${i}`,
      label,
      value,
      display:
        str(pick(r, ['amount_display', 'display'])) ??
        (value ? (moneyVals ? money(value) : String(value)) : ''),
      pct: pctRaw !== undefined ? Math.min(100, Math.max(0, pctRaw)) : (value / max) * 100,
      isToday: r.is_today === true || r.today === true,
      showLabel: r.show_label !== false,
    };
  });
}

/** Bar neeche se badhta hai (web .bar height transition jaisa). */
function GrowBar({ pct, today, zero }: { pct: number; today: boolean; zero: boolean }) {
  const v = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const a = Animated.timing(v, {
      toValue: 1,
      duration: 550,
      easing: Easing.bezier(0.2, 0.8, 0.3, 1),
      useNativeDriver: false,
    });
    a.start();
    return () => a.stop();
  }, [v, pct]);
  const height = zero
    ? 2
    : v.interpolate({ inputRange: [0, 1], outputRange: [2, Math.max(6, (pct / 100) * 72)] });
  return (
    <Animated.View
      style={[
        styles.bar,
        { height },
        zero
          ? styles.barZero
          : today
            ? styles.barToday
            : styles.barNormal,
      ]}
    />
  );
}

function BarChart({ days, showValues }: { days: ChartDay[]; showValues: boolean }) {
  // Month/custom me bars ghane hote hain: backend show_label har
  // 5th/7th date par deta hai. Label apne column se chauda rakha
  // hai taaki asli date ("5 Dec") dikhe, "..." kabhi nahi.
  const dense = days.length > 10;
  return (
    <View style={styles.chart}>
      {days.map((d) => (
        <View key={d.key} style={styles.chartCol}>
          {showValues ? (
            <Text
              style={[styles.chartVal, dense && styles.chartValDense]}
              numberOfLines={1}
            >
              {d.value && (!dense || d.showLabel) ? d.display : ''}
            </Text>
          ) : null}
          <View style={styles.barWrap}>
            <GrowBar pct={d.pct} today={d.isToday} zero={!d.value} />
          </View>
          <Text
            style={[
              styles.chartDay,
              dense && styles.chartDayDense,
              d.isToday && styles.chartToday,
            ]}
            numberOfLines={1}
            allowFontScaling={false}
          >
            {d.showLabel ? d.label : ''}
          </Text>
        </View>
      ))}
    </View>
  );
}


/** NoteLine jaisa, lekin important shabd bold (web <b> wala niyam). */
function BoldNote({ icon = 'information-circle-outline', children }: { icon?: keyof typeof Ionicons.glyphMap; children: React.ReactNode }) {
  return (
    <View style={styles.boldNote}>
      <Ionicons name={icon} size={18} color={colors.muted} />
      <Text style={styles.boldNoteText}>{children}</Text>
    </View>
  );
}

export function ReportScreen({
  onOpenTab,
}: {
  /** Stat card tap par Bookings/Leads tab — coordinator wiring karega.
   *  Handler na ho to card dabne wala nahi banta (nakli button nahi). */
  onOpenTab?: (tab: string) => void;
}) {
  const { lang, t } = useI18n();
  const [period, setPeriod] = useState<Period>('week');
  const [customOpen, setCustomOpen] = useState(false);
  const [fromDate, setFromDate] = useState<Date | null>(null);
  const [toDate, setToDate] = useState<Date | null>(null);
  const [rangeError, setRangeError] = useState(false);
  const [applied, setApplied] = useState<{ from: string; to: string } | null>(null);

  const queryString =
    period === 'custom' && applied
      ? `?period=custom&date_from=${encodeURIComponent(applied.from)}&date_to=${encodeURIComponent(applied.to)}`
      : `?period=${period}`;
  const q = useQuery({
    queryKey: ['more', 'report', period, applied?.from ?? '', applied?.to ?? ''],
    queryFn: () => apiRequest<Obj>(`/report${queryString}`),
  });

  const d = useMemo(() => {
    const root = obj(q.data);
    const r = Object.keys(obj(root.report)).length ? obj(root.report) : root;
    const stats = obj(pick(r, ['stats', 'summary', 'totals']));
    const tpl = obj(r.tpl);
    const s = (keys: string[]) => pick(stats, keys) ?? pick(r, keys);
    return {
      rangeLabel: str(pick(r, ['range_label', 'rangeLabel', 'period_label'])),
      rangeNote: str(pick(r, ['report_range_note', 'range_note', 'note'])),
      actionLabel:
        str(pick(tpl, ['action_label'])) ??
        str(pick(r, ['action_label', 'bookings_label'])) ??
        tr(lang, L.totalBookings),
      actionSingular:
        str(pick(tpl, ['action_singular'])) ??
        str(pick(r, ['action_singular'])) ??
        t('app.booking_word'),
      total: num(s(['total', 'total_bookings', 'bookings', 'count'])),
      deltaLabel: str(s(['delta_label', 'delta'])),
      deltaClass: str(s(['delta_class'])),
      completed: num(s(['completed', 'complete', 'completed_count'])),
      remaining: num(s(['remaining', 'pending', 'remaining_count'])),
      cancelled: num(s(['cancelled', 'cancelled_count', 'canceled'])),
      collection: s(['collection', 'collection_inr', 'collection_display', 'revenue', 'revenue_inr']),
      bestDay: str(s(['best_day_label', 'best_day'])),
      leads: num(s(['leads', 'new_leads', 'leads_count'])),
      hot: num(s(['hot', 'hot_leads', 'hot_count'])),
      upcomingCount: num(pick(r, ['upcoming_expected_count', 'upcoming_count'])),
      upcomingAmount: pick(r, ['upcoming_expected_amount', 'upcoming_amount', 'upcoming_expected_inr']),
      weekTotal: pick(r, ['week_total', 'week_collection', 'week_collection_inr']),
      weekChart: chartDays(
        arr(pick(r, ['week_chart', 'week', 'collection_chart'])),
        ['amount', 'amount_inr', 'value', 'collection', 'collection_inr'],
        true,
      ),
      aiCost: pick(r, ['ai_cost', 'ai_cost_inr', 'cost_today', 'ai_cost_today_inr']),
      aiConversations: num(pick(r, ['ai_conversations', 'conversations', 'conversations_today'])),
      perConversation: pick(r, ['per_conversation', 'per_conversation_inr', 'cost_per_conversation']),
      avgS: str(pick(r, ['avg_s', 'avg_reply', 'avg_reply_s', 'avg_reply_time'])),
      p95S: str(pick(r, ['p95_s', 'p95', 'p95_reply_s'])),
      costChart: chartDays(
        arr(pick(r, ['cost_chart', 'ai_cost_chart'])),
        ['amount', 'amount_inr', 'cost', 'cost_inr', 'value'],
        true,
      ),
      costWeek: pick(r, ['cost_week', 'ai_cost_week', 'ai_cost_7d_inr', 'cost_7d']),
      topServices: arr(pick(r, ['top_services', 'services', 'top'])).map((svc, i) => ({
        key: `${str(pick(svc, ['id', 'name', 'service_name'])) ?? 'svc'}-${i}`,
        name: str(pick(svc, ['name', 'service_name', 'label'])) ?? '—',
        count: num(pick(svc, ['count', 'bookings', 'total'])),
        revenue: pick(svc, ['revenue', 'revenue_inr', 'collection', 'collection_inr', 'amount']),
        pct: Math.min(100, Math.max(0, num(pick(svc, ['pct', 'percent'])) ?? 0)),
      })),
      daily: chartDays(
        arr(pick(r, ['daily', 'daily_chart', 'days'])),
        ['count', 'bookings', 'total', 'value'],
        false,
      ),
    };
  }, [q.data, lang, t]);

  // Top service bar pct backend na de to sabse bade count se banta hai.
  const svcMax = Math.max(1, ...d.topServices.map((s) => s.count ?? 0));

  function applyCustom() {
    if (!fromDate || !toDate || fromDate > toDate) {
      setRangeError(true);
      return;
    }
    setRangeError(false);
    setApplied({ from: isoOf(fromDate), to: isoOf(toDate) });
    setPeriod('custom');
  }

  const periods: { key: Period; label: string }[] = [
    { key: 'today', label: tr(lang, L.periodToday) },
    { key: 'week', label: tr(lang, L.periodWeek) },
    { key: 'month', label: tr(lang, L.periodMonth) },
  ];

  const statCard = (
    value: string,
    label: string,
    sub: React.ReactNode,
    tab?: string,
  ) => {
    const inner = (
      <>
        <Text style={styles.statValue}>{value}</Text>
        <Text style={styles.statLabel}>{label}</Text>
        <View style={styles.statSubWrap}>{sub}</View>
      </>
    );
    if (tab && onOpenTab) {
      return (
        <Pressable
          onPress={() => onOpenTab(tab)}
          accessibilityRole="button"
          accessibilityLabel={`${label}: ${value}`}
          style={({ pressed }) => [styles.stat, pressed && styles.pressed]}
        >
          {inner}
        </Pressable>
      );
    }
    return <View style={styles.stat}>{inner}</View>;
  };

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle title={t('more.report')} sub={tr(lang, L.subtitle)} />

      {/* Web .period-tabs */}
      <View style={styles.periodTabs} accessibilityRole="tablist">
        {periods.map((p) => {
          const active = period === p.key;
          return (
            <Pressable
              key={p.key}
              onPress={() => setPeriod(p.key)}
              hitSlop={6}
              accessibilityRole="tab"
              accessibilityState={{ selected: active }}
              accessibilityLabel={p.label}
              style={({ pressed }) => [styles.periodTabWrap, pressed && styles.tabPressed]}
            >
              {active ? (
                <Gradient colors={GRADIENTS.chip} style={styles.periodTabActive}>
                  <Text style={styles.periodTextActive}>{p.label}</Text>
                </Gradient>
              ) : (
                <View style={styles.periodTab}>
                  <Text style={styles.periodText}>{p.label}</Text>
                </View>
              )}
            </Pressable>
          );
        })}
      </View>

      <View style={styles.rangeLine}>
        <Text style={styles.rangeLabel} numberOfLines={1}>
          {d.rangeLabel ??
            (period === 'custom' && applied
              ? `${applied.from} – ${applied.to}`
              : periods.find((p) => p.key === period)?.label ?? '')}
        </Text>
        <Pressable
          onPress={() => setCustomOpen((v) => !v)}
          hitSlop={6}
          accessibilityRole="button"
          accessibilityLabel={tr(lang, L.custom)}
          accessibilityState={{ expanded: customOpen }}
          style={({ pressed }) => [
            styles.rangeToggle,
            customOpen && styles.rangeToggleOn,
            pressed && styles.pressed,
          ]}
        >
          <Ionicons name="calendar-outline" size={17} color={colors.brand} />
          <Text style={styles.rangeToggleText}>{tr(lang, L.custom)}</Text>
        </Pressable>
      </View>

      {customOpen || period === 'custom' ? (
        <FxSlide index={0}>
          <View style={styles.rangeForm}>
            <View style={styles.rangeFields}>
              <View style={styles.field}>
                <DateTimeField
                  mode="date"
                  value={fromDate}
                  onChange={setFromDate}
                  label={tr(lang, L.from)}
                />
              </View>
              <View style={styles.field}>
                <DateTimeField
                  mode="date"
                  value={toDate}
                  onChange={setToDate}
                  label={tr(lang, L.to)}
                />
              </View>
            </View>
            {rangeError ? (
              <Text style={styles.rangeError}>{tr(lang, L.rangeBad)}</Text>
            ) : null}
            <FxButton
              variant="liquid"
              state={q.isFetching && period === 'custom' ? 'busy' : 'idle'}
              onPress={applyCustom}
              accessibilityLabel={tr(lang, L.view)}
              style={styles.viewBtn}
              background={<Gradient colors={GRADIENTS.primary} style={styles.viewBg} />}
              busyContent={<Text style={styles.viewText}>{t('common.loading')}</Text>}
            >
              <Text style={styles.viewText}>{tr(lang, L.view)}</Text>
            </FxButton>
          </View>
        </FxSlide>
      ) : null}

      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

      {q.data ? (
        <>
          {d.rangeNote ? <NoteLine text={d.rangeNote} /> : null}

          <FxSlide index={0}>
            <View style={styles.stats}>
              {statCard(
                d.total === undefined ? '—' : String(d.total),
                d.actionLabel,
                d.deltaLabel ? (
                  <Text
                    style={[
                      styles.statSub,
                      d.deltaClass?.includes('down')
                        ? styles.dlDown
                        : d.deltaClass?.includes('up')
                          ? styles.dlUp
                          : styles.dlFlat,
                    ]}
                  >
                    {d.deltaLabel}
                  </Text>
                ) : null,
                'Bookings',
              )}
              {statCard(
                d.completed === undefined ? '—' : String(d.completed),
                tr(lang, L.complete),
                <Text style={styles.statSub}>
                  <Text style={styles.dlAmber}>
                    {tr(lang, L.remaining, { n: d.remaining === undefined ? '—' : String(d.remaining) })}
                  </Text>
                  {d.cancelled ? (
                    <Text style={styles.dlRed}>
                      {` · ${tr(lang, L.cancelled, { n: String(d.cancelled) })}`}
                    </Text>
                  ) : null}
                </Text>,
                'Bookings',
              )}
              {statCard(
                amtText(d.collection),
                tr(lang, L.collection),
                d.bestDay ? <Text style={styles.statSub}>{d.bestDay}</Text> : null,
              )}
              {statCard(
                d.leads === undefined ? '—' : String(d.leads),
                tr(lang, L.newLeads),
                <Text style={styles.statSub}>
                  {tr(lang, L.hot, { n: d.hot === undefined ? '—' : String(d.hot) })}
                </Text>,
                'Leads',
              )}
            </View>
          </FxSlide>

          {d.upcomingCount ? (
            <View style={styles.upcomingNote}>
              <Ionicons name="calendar-outline" size={18} color={colors.brandDeep} />
              <Text style={styles.upcomingText}>
                <Text style={styles.bold}>
                  {tr(lang, L.upcoming, {
                    count: String(d.upcomingCount),
                    amt: plainAmt(d.upcomingAmount),
                  })}
                </Text>{' '}
                {tr(lang, L.upcomingNote)}
              </Text>
            </View>
          ) : null}

          {d.weekChart.length ? (
            <FxSlide index={1}>
              <View style={styles.panel}>
                <View style={styles.panelHead}>
                  <Text style={styles.panelTitle}>{tr(lang, L.weekCollection)}</Text>
                  <Text style={styles.panelAmt}>{amtText(d.weekTotal)}</Text>
                </View>
                <BarChart days={d.weekChart} showValues />
              </View>
            </FxSlide>
          ) : null}

          <FxSlide index={2}>
            <View style={styles.panel}>
              <View style={styles.panelHead}>
                <Text style={styles.panelTitle}>{tr(lang, L.aiCost)}</Text>
                <Text style={styles.panelAmt}>{amtText(d.aiCost)}</Text>
              </View>
              <Text style={styles.costLine}>
                {tr(lang, L.aiTodayPre)}
                <Text style={styles.bold}>{amtText(d.aiCost)}</Text>
                {' · '}
                <Text style={styles.bold}>{d.aiConversations ?? '—'}</Text>
                {' conversations · '}
                <Text style={styles.bold}>{amtText(d.perConversation)}</Text>
                /conversation
              </Text>
              {d.avgS || d.p95S ? (
                <Text style={styles.costLine}>
                  {tr(lang, L.avgReplyPre)}
                  <Text style={styles.bold}>{d.avgS ?? '—'}</Text>
                  {' · p95 '}
                  <Text style={styles.bold}>{d.p95S ?? '—'}</Text>
                </Text>
              ) : null}
              {d.costChart.length ? <BarChart days={d.costChart} showValues={false} /> : null}
              {d.costWeek !== undefined ? (
                <Text style={styles.costNote}>
                  {tr(lang, L.costMeasuredPre)}
                  <Text style={styles.bold}>{amtText(d.costWeek)}</Text>
                </Text>
              ) : null}
            </View>
          </FxSlide>

          <FxSlide index={3}>
            <View style={styles.panel}>
              <View style={styles.panelHead}>
                <Text style={styles.panelTitle}>{tr(lang, L.topServices)}</Text>
                <Text style={styles.panelSide}>
                  {period === 'week' ? tr(lang, L.thisWeek) : (d.rangeLabel ?? '')}
                </Text>
              </View>
              {d.topServices.length ? (
                d.topServices.map((svc, i) => (
                  <View
                    key={svc.key}
                    style={[styles.svcRow, i < d.topServices.length - 1 && styles.rowBorder]}
                  >
                    <View style={styles.svcMain}>
                      <Text style={styles.svcName}>{svc.name}</Text>
                      <Text style={styles.svcSub}>
                        <Text style={styles.bold}>{amtText(svc.revenue)}</Text>{' '}
                        {tr(lang, L.svcCollectionWord)}
                      </Text>
                      <View style={styles.svcBarTrack}>
                        <Gradient
                          colors={GRADIENTS.chip}
                          style={[
                            styles.svcBarFill,
                            {
                              width: `${svc.pct || ((svc.count ?? 0) / svcMax) * 100}%`,
                            },
                          ]}
                        />
                      </View>
                    </View>
                    <Text style={styles.svcCount}>{svc.count ?? '—'}</Text>
                  </View>
                ))
              ) : (
                <Text style={styles.muted}>{tr(lang, L.empty)}</Text>
              )}
            </View>
          </FxSlide>

          {d.daily.length ? (
            <FxSlide index={4}>
              <View style={styles.panel}>
                <View style={styles.panelHead}>
                  <Text style={styles.panelTitle}>
                    {tr(lang, L.daily, { action: d.actionLabel.toLowerCase() })}
                  </Text>
                  <Text style={styles.panelSide}>{tr(lang, L.chosenRange)}</Text>
                </View>
                <BarChart days={d.daily} showValues />
              </View>
            </FxSlide>
          ) : null}

          {d.total === 0 && !d.weekChart.length && !d.daily.length ? (
            <EmptyCard big={tr(lang, L.empty)} />
          ) : null}

          <BoldNote icon="bar-chart-outline">
            {tr(lang, L.liveNotePre)}
            <Text style={styles.bold}>{d.actionSingular}</Text>
            {tr(lang, L.liveNotePost)}
          </BoldNote>
        </>
      ) : null}
    </ScreenScroll>
  );
}

export default ReportScreen;

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  periodTabs: {
    flexDirection: 'row',
    gap: 4,
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 4,
  },
  periodTabWrap: { flex: 1, borderRadius: 10 },
  tabPressed: { opacity: 0.75 },
  periodTab: {
    minHeight: 44,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  periodTabActive: {
    minHeight: 44,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 12,
    shadowColor: colors.brand,
    shadowOpacity: 0.28,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  periodText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.muted },
  periodTextActive: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#fff' },
  rangeLine: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  rangeLabel: {
    flex: 1,
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    color: '#45698C',
  },
  rangeToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    minHeight: 44,
    paddingHorizontal: 14,
    borderRadius: 999,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  rangeToggleOn: { backgroundColor: colors.surface2, borderColor: colors.brand },
  rangeToggleText: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  rangeForm: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
    gap: 8,
  },
  rangeFields: { flexDirection: 'row', gap: 8 },
  field: { flex: 1, gap: 5 },
  fieldLabel: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandInk },
  input: {
    minHeight: 43,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    paddingVertical: 9,
    paddingHorizontal: 12,
    fontFamily: fonts.body,
    fontSize: 14.5,
    color: colors.ink2,
    backgroundColor: '#fff',
  },
  rangeHint: { fontFamily: fonts.body, fontSize: 12.5, color: colors.muted },
  rangeError: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: '#DC2626' },
  viewBtn: {
    minHeight: 43,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  viewBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  viewText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: '#fff' },
  stats: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  stat: {
    flexBasis: '48%',
    flexGrow: 1,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
    minHeight: 104,
  },
  statValue: {
    fontFamily: fonts.bodyBold,
    fontSize: 24,
    color: colors.brandInk,
    letterSpacing: -0.4,
  },
  statLabel: {
    fontFamily: fonts.bodySemi,
    fontSize: 12,
    color: colors.muted,
    marginTop: 3,
    lineHeight: 16,
  },
  statSubWrap: { marginTop: 'auto', paddingTop: 6 },
  statSub: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: '#45698C', lineHeight: 16 },
  dlUp: { color: '#166534' },
  dlDown: { color: '#B91C1C' },
  dlFlat: { color: colors.muted },
  dlAmber: { color: '#B45309', fontFamily: fonts.bodyBold },
  dlRed: { color: '#C2410C', fontFamily: fonts.bodyBold },
  upcomingNote: {
    flexDirection: 'row',
    gap: 9,
    alignItems: 'flex-start',
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 13,
  },
  upcomingText: {
    flex: 1,
    fontFamily: fonts.body,
    fontSize: 13,
    lineHeight: 19,
    color: colors.ink2,
  },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  panel: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 15,
  },
  panelHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    marginBottom: 8,
  },
  panelTitle: { flex: 1, fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandInk },
  panelAmt: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  panelSide: { fontFamily: fonts.bodyMedium, fontSize: 12, color: colors.muted },
  chart: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 6 },
  chartCol: { flex: 1, alignItems: 'center', gap: 5, minWidth: 0 },
  chartVal: { fontFamily: fonts.bodyBold, fontSize: 10, color: colors.ink2, height: 14 },
  barWrap: { height: 76, justifyContent: 'flex-end', alignItems: 'center' },
  bar: { width: 20, maxWidth: '80%', borderTopLeftRadius: 5, borderTopRightRadius: 5 },
  barNormal: { backgroundColor: '#7DD3FC' },
  barToday: { backgroundColor: colors.brand },
  barZero: { backgroundColor: colors.lineStrong, borderRadius: 2 },
  chartDay: {
    fontFamily: fonts.bodySemi,
    fontSize: 11,
    color: colors.faint,
    textAlign: 'center',
  },
  // Ghane chart me label column se chauda — asli date dikhegi,
  // "..." nahi (sirf har 5th/7th label aata hai, jagah hai).
  chartDayDense: { width: 46, fontSize: 10.5 },
  chartValDense: { width: 46, textAlign: 'center', fontSize: 9.5 },
  chartToday: { color: colors.brandDeep, fontFamily: fonts.bodyBold },
  costLine: {
    fontFamily: fonts.bodyMedium,
    fontSize: 13.5,
    lineHeight: 20,
    color: colors.ink2,
    marginBottom: 3,
  },
  costNote: { fontFamily: fonts.body, fontSize: 12.5, color: colors.muted, marginTop: 8 },
  svcRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 11 },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  svcMain: { flex: 1, gap: 2 },
  svcName: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandInk },
  svcSub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C' },
  svcBarTrack: {
    height: 6,
    borderRadius: 99,
    backgroundColor: colors.surface3,
    overflow: 'hidden',
    marginTop: 6,
  },
  svcBarFill: { height: '100%', borderRadius: 99, minWidth: 4 },
  svcCount: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  muted: { fontFamily: fonts.body, fontSize: 13.5, color: '#45698C', paddingVertical: 6 },
});
