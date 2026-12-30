// Security jaanch — web security.html hu-bahu: severity filter
// chips (Sab / Gambheer / Dhyaan do / Halka), "Aakhri events"
// list (shield icon, label, meaning, detail, customer · when,
// severity badge), empty states, masked-number note.
// Shabd web i18n.py se.
// Data: GET /security — contract {checks:[{label,status,detail}]}
// aur web wala {security_events:[{label,meaning,detail,customer,
// when,when_rel,severity,severity_label}]} dono padhe jate hain.
// Filter asal hai (client-side, wahi data chhanta hai).
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { apiRequest } from '../../api/client';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  LoadingCard,
  LoadMoreButton,
  PageTitle,
  relTime,
  ScreenScroll,
  SectionHead,
  type BadgeKind,
} from '../../components/DataUi';
import { useI18n, type Lang } from '../../i18n';
import { useVisibleCount } from '../../listHelpers';
import { useSession } from '../../auth/session';
import { colors, fonts, radius } from '../../theme';

type Dict = Record<Lang, string>;
const L = {
  title: { hinglish: 'Security jaanch', english: 'Security check', hindi: 'सुरक्षा जाँच' },
  sub: { hinglish: 'Login fail, chaalaki ki koshish, roke gaye kaam — jo hua, yahin dikhega. Ye page sirf owner ke liye hai.', english: 'Failed logins, trick attempts, blocked actions — whatever happened shows here. This page is for the owner only.', hindi: 'नाकाम लॉगिन, चालाकी की कोशिश, रोके गए काम — जो हुआ, यहीं दिखेगा। यह पेज सिर्फ़ मालिक के लिए है।' },
  filterAll: { hinglish: 'Sab', english: 'All', hindi: 'सब' },
  sevHigh: { hinglish: 'Gambheer', english: 'Serious', hindi: 'गंभीर' },
  sevMedium: { hinglish: 'Dhyaan do', english: 'Keep an eye', hindi: 'ध्यान दें' },
  sevLow: { hinglish: 'Halka', english: 'Minor', hindi: 'हल्का' },
  listTitle: { hinglish: 'Aakhri events', english: 'Latest events', hindi: 'आखिरी घटनाएँ' },
  countLine: { hinglish: '{n} event dikh rahe hain', english: 'Showing {n} events', hindi: '{n} घटनाएँ दिख रही हैं' },
  empty: { hinglish: 'Abhi koi security event nahi hai', english: 'No security events yet', hindi: 'अभी कोई सुरक्षा घटना नहीं है' },
  emptySub: { hinglish: 'Login fail ya chaalaki ki koshish hogi to yahan apne aap aa jayegi.', english: 'A failed login or trick attempt will appear here on its own.', hindi: 'नाकाम लॉगिन या चालाकी की कोशिश होगी तो यहाँ अपने आप आ जाएगी।' },
  emptyFilter: { hinglish: 'Is gambheerta ka koi event nahi hai', english: 'No events at this severity', hindi: 'इस गंभीरता की कोई घटना नहीं है' },
  customer: { hinglish: 'Customer', english: 'Customer', hindi: 'ग्राहक' },
  notePre: { hinglish: 'Customer ka number hamesha ', english: 'Customer numbers always show ', hindi: 'ग्राहक का नंबर हमेशा ' },
  noteBold1: { hinglish: 'chhupa (masked)', english: 'masked', hindi: 'छिपा (masked)' },
  noteMid: { hinglish: ' dikhta hai. ', english: '. ', hindi: ' दिखता है। ' },
  noteBold2: { hinglish: 'Password ya token yahan kabhi nahi aata.', english: 'Passwords and tokens never appear here.', hindi: 'पासवर्ड या टोकन यहाँ कभी नहीं आता।' },
  statusOk: { hinglish: 'Theek hai', english: 'OK', hindi: 'ठीक है' },
  statusWarn: { hinglish: 'Dhyaan do', english: 'Keep an eye', hindi: 'ध्यान दें' },
  statusBad: { hinglish: 'Gambheer', english: 'Serious', hindi: 'गंभीर' },
  sevUnknown: { hinglish: 'Pata nahi — gambheer mano', english: 'Unknown — treat as serious', hindi: 'पता नहीं — गंभीर मानें' },
} satisfies Record<string, Dict>;

function tr(lang: Lang, d: Dict, vars?: Record<string, string>): string {
  let s = d[lang] ?? d.english;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, v);
  return s;
}

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {};
const arr = (v: unknown): Obj[] =>
  Array.isArray(v) ? (v.filter((x) => x && typeof x === 'object') as Obj[]) : [];
function pick(o: Obj, keys: string[]): unknown {
  for (const k of keys) if (o[k] !== undefined && o[k] !== null) return o[k];
  return undefined;
}
const str = (v: unknown): string | undefined =>
  typeof v === 'string' && v.trim() !== '' ? v : typeof v === 'number' ? String(v) : undefined;

type Severity = 'high' | 'medium' | 'low' | 'unknown';
type FilterKey = 'all' | 'high' | 'medium' | 'low';
type Filter = FilterKey;

interface SecEvent {
  key: string;
  label: string;
  meaning?: string;
  detail?: string;
  customer?: string;
  when?: string;
  whenRel?: string;
  severity: Severity;
  severityLabel?: string;
  isCheck: boolean;
  statusOk: boolean;
}

/** severity/status ke har sambhav naam ko high/medium/low me badlo. */
function toSeverity(raw: string | undefined, okFlag: unknown): Severity {
  const s = (raw ?? '').toLowerCase();
  if (['high', 'serious', 'critical', 'fail', 'failed', 'bad', 'error', 'danger', 'blocked'].includes(s))
    return 'high';
  if (['medium', 'warn', 'warning', 'attention', 'moderate'].includes(s)) return 'medium';
  if (['low', 'minor', 'info', 'ok', 'pass', 'passed', 'good', 'success'].includes(s)) return 'low';
  if (okFlag === false) return 'high';
  if (okFlag === true) return 'low';
  // Unknown severity halki nahi (audit 21) — saaf unknown,
  // gambheer jaisa treat hoga.
  return 'unknown';
}

const SEV_STYLE: Record<Severity, { bg: string; fg: string; badge: BadgeKind }> = {
  high: { bg: '#FDECEC', fg: '#DC2626', badge: 'bad' },
  medium: { bg: '#FEF3D8', fg: '#B45309', badge: 'warm' },
  low: { bg: colors.accentSoft, fg: colors.accentDeep, badge: 'info' },
  unknown: { bg: '#FDECEC', fg: '#DC2626', badge: 'bad' },
};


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

export function SecurityScreen() {
  const { lang, t } = useI18n();
  const { state } = useSession();
  const isOwner = state.status === 'signedIn' && state.user?.role === 'owner';
  const [filter, setFilter] = useState<Filter>('all');
  const q = useQuery({
    queryKey: ['more', 'security'],
    queryFn: () => apiRequest<Obj>('/security'),
    enabled: isOwner,
  });

  const events = useMemo<SecEvent[]>(() => {
    const root = obj(q.data);
    const rows = [
      ...arr(pick(root, ['security_events', 'events', 'items'])),
      ...arr(root.checks),
    ];
    return rows.map((ev, i) => {
      const severityRaw = str(pick(ev, ['severity', 'level', 'status', 'state', 'result']));
      const severity = toSeverity(severityRaw, pick(ev, ['ok', 'passed']));
      const created = str(pick(ev, ['created_at', 'at', 'timestamp', 'time']));
      const whenText = str(pick(ev, ['when', 'when_label', 'date_label']));
      return {
        key: `${str(pick(ev, ['id', 'event_id'])) ?? 'ev'}-${i}`,
        label:
          str(pick(ev, ['label', 'title', 'name', 'event', 'check', 'type_label'])) ?? '—',
        meaning: str(pick(ev, ['meaning', 'subtitle', 'description', 'sub', 'message'])),
        detail: str(pick(ev, ['detail', 'details', 'extra'])),
        customer: str(pick(ev, ['customer', 'customer_name', 'customer_masked', 'phone_masked'])),
        when: whenText ?? created,
        whenRel:
          str(pick(ev, ['when_rel', 'relative', 'ago'])) ??
          (created && !whenText && !Number.isNaN(new Date(created).getTime())
            ? relTime(created, t)
            : undefined),
        severity,
        severityLabel: str(pick(ev, ['severity_label', 'status_label', 'badge_label'])),
        isCheck: ev.status !== undefined && ev.severity === undefined,
        statusOk: severity === 'low',
      };
    });
  }, [q.data, t]);

  const filtered =
    filter === 'all'
      ? events
      : events.filter(
          (e) => e.severity === filter || (filter === 'high' && e.severity === 'unknown'),
        );
  // Audit3-D: pehle 30 event, "Aur dikhao" par badhe.
  const visible = useVisibleCount(30);
  const { shown, hasMore: hasMoreShown } = visible.slice(filtered);
  const counts: Record<Filter, number> = {
    all: events.length,
    high: events.filter((e) => e.severity === 'high' || e.severity === 'unknown').length,
    medium: events.filter((e) => e.severity === 'medium').length,
    low: events.filter((e) => e.severity === 'low').length,
  };

  const chips: { key: Filter; label: string }[] = [
    { key: 'all', label: tr(lang, L.filterAll) },
    { key: 'high', label: tr(lang, L.sevHigh) },
    { key: 'medium', label: tr(lang, L.sevMedium) },
    { key: 'low', label: tr(lang, L.sevLow) },
  ];

  const sevLabel = (e: SecEvent): string => {
    if (e.severity === 'unknown') return tr(lang, L.sevUnknown);
    if (e.severityLabel && ['high', 'medium', 'low'].includes(e.severity)) {
      // Backend label bhasha se alag ho sakta hai — apni bhasha wala
      // shabd hi dikhega, raw enum nahi.
    }
    if (e.isCheck)
      return e.severity === 'high'
        ? tr(lang, L.statusBad)
        : e.severity === 'medium'
          ? tr(lang, L.statusWarn)
          : tr(lang, L.statusOk);
    return e.severity === 'high'
      ? tr(lang, L.sevHigh)
      : e.severity === 'medium'
        ? tr(lang, L.sevMedium)
        : tr(lang, L.sevLow);
  };

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle title={tr(lang, L.title)} sub={tr(lang, L.sub)} />
      {!isOwner ? (
        <EmptyCard big={t('audit.owner_only')} sub={tr(lang, L.sub)} />
      ) : null}

      <View style={styles.chips}>
        {chips.map((c) => {
          const on = filter === c.key;
          return (
            <Pressable
              key={c.key}
              onPress={() => { setFilter(c.key); visible.reset(); }}
              accessibilityRole="button"
              accessibilityLabel={`${c.label} (${counts[c.key]})`}
              accessibilityState={{ selected: on }}
              hitSlop={6}
              style={({ pressed }) => [
                styles.chip,
                on && styles.chipOn,
                pressed && !on && styles.chipPressed,
              ]}
            >
              <Text style={[styles.chipText, on && styles.chipTextOn]}>
                {c.label}
                {q.data ? ` · ${counts[c.key]}` : ''}
              </Text>
            </Pressable>
          );
        })}
      </View>

      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

      {q.data ? (
        <>
          <SectionHead
            title={tr(lang, L.listTitle)}
            right={tr(lang, L.countLine, { n: String(filtered.length) })}
          />
          {shown.length ? (
            <View style={styles.rows}>
              {shown.map((e, i) => {
                const sev = SEV_STYLE[e.severity];
                return (
                  <FxSlide key={e.key} index={Math.min(i, 7)}>
                    <View style={[styles.row, i < shown.length - 1 && styles.rowBorder]}>
                      <View style={[styles.iconBox, { backgroundColor: sev.bg }]}>
                        <Ionicons
                          name={
                            e.isCheck && e.statusOk
                              ? 'shield-checkmark-outline'
                              : 'shield-outline'
                          }
                          size={19}
                          color={sev.fg}
                        />
                      </View>
                      <View style={styles.rowMain}>
                        <Text style={styles.rowTitle}>{e.label}</Text>
                        {e.meaning ? <Text style={styles.rowBody}>{e.meaning}</Text> : null}
                        {e.detail && e.detail !== e.meaning ? (
                          <Text style={styles.rowBody}>{e.detail}</Text>
                        ) : null}
                        {e.customer || e.when ? (
                          <Text style={styles.rowWhen}>
                            {[
                              e.customer
                                ? `${tr(lang, L.customer)}: ${e.customer}`
                                : null,
                              e.when,
                              e.whenRel && e.whenRel !== e.when ? e.whenRel : null,
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </Text>
                        ) : null}
                      </View>
                      <Badge
                        kind={e.isCheck && e.statusOk ? 'ok' : sev.badge}
                        label={sevLabel(e)}
                      />
                    </View>
                  </FxSlide>
                );
              })}
            </View>
          ) : (
            <EmptyCard
              big={filter === 'all' ? tr(lang, L.empty) : tr(lang, L.emptyFilter)}
              sub={tr(lang, L.emptySub)}
            />
          )}
          <LoadMoreButton hasMore={hasMoreShown} onPress={visible.showMore} />
          <BoldNote icon="shield-checkmark-outline">
            {tr(lang, L.notePre)}
            <Text style={styles.bold}>{tr(lang, L.noteBold1)}</Text>
            {tr(lang, L.noteMid)}
            <Text style={styles.bold}>{tr(lang, L.noteBold2)}</Text>
          </BoldNote>
        </>
      ) : null}
    </ScreenScroll>
  );
}

export default SecurityScreen;

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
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
  chipOn: { backgroundColor: colors.brand, borderColor: colors.brand },
  chipPressed: { backgroundColor: colors.accentSoft, transform: [{ scale: 0.97 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.ink2 },
  chipTextOn: { color: '#fff', fontFamily: fonts.bodyBold },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 11, padding: 13 },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  iconBox: {
    width: 38,
    height: 38,
    borderRadius: 11,
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  rowMain: { flex: 1, gap: 2 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14, lineHeight: 19, color: colors.brandInk },
  rowBody: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 17, color: '#45698C' },
  rowWhen: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: colors.muted, marginTop: 2 },
});
