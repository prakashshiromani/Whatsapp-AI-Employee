// Evals — web evals.html hu-bahu: 3 stat card (Total sawal /
// Sahi / Galat), Pass rate progress panel + handoff line,
// "Galat jawab wale sawal" list, sab-pass empty, no-run empty,
// raw proof fallback, neeche note. Shabd web i18n.py se.
// Data: GET /evals -> {items, summary} (contract) aur web wala
// {eval:{total,passed,failed_count,pct,handoffs,file,failed,raw}}
// dono defensive tareeke se padhe jate hain.
// Rerun button nahi hai — contract me rerun endpoint nahi diya,
// nakli button nahi banega. Pull-to-refresh asal hai.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef } from 'react';
import { Animated, Easing, StyleSheet, Text, View } from 'react-native';

import { apiRequest } from '../../api/client';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  LoadingCard,
  PageTitle,
  ScreenScroll,
  SectionHead,
} from '../../components/DataUi';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useI18n, type Lang } from '../../i18n';
import { colors, fonts, radius } from '../../theme';

type Dict = Record<Lang, string>;
const L = {
  sub: { hinglish: 'Ye screen tumhare liye hai — aakhri eval run ka asal result.', english: 'This screen is for you — the real result of the last eval run.', hindi: 'यह स्क्रीन आपके लिए है — आखिरी eval रन का असली नतीजा।' },
  total: { hinglish: 'Total sawal', english: 'Total questions', hindi: 'कुल सवाल' },
  passed: { hinglish: 'Sahi', english: 'Passed', hindi: 'सही' },
  failed: { hinglish: 'Galat', english: 'Failed', hindi: 'गलत' },
  passPct: { hinglish: '{pct}% pass', english: '{pct}% passed', hindi: '{pct}% पास' },
  fixNeeded: { hinglish: 'Sudharna hai', english: 'Needs fixing', hindi: 'सुधारना है' },
  allPass: { hinglish: 'Sab pass', english: 'All passed', hindi: 'सब पास' },
  passRate: { hinglish: 'Pass rate', english: 'Pass rate', hindi: 'पास दर' },
  handoffs: { hinglish: 'Handoff wale cases: {n}', english: 'Cases that went to handoff: {n}', hindi: 'हैंडऑफ़ वाले केस: {n}' },
  failedTitle: { hinglish: 'Galat jawab wale sawal', english: 'Questions with wrong answers', hindi: 'गलत जवाब वाले सवाल' },
  failedBadge: { hinglish: 'Galat', english: 'Wrong', hindi: 'गलत' },
  emptyAllPass: { hinglish: 'Koi galat jawab nahi — sab pass', english: 'No wrong answers — everything passed', hindi: 'कोई गलत जवाब नहीं — सब पास' },
  emptyAllPassSub: { hinglish: 'AI ne har sawal ka sahi jawab diya. Naya run chalane par result yahan badal jayega.', english: 'The AI answered every question correctly. A new run will update this result.', hindi: 'AI ने हर सवाल का सही जवाब दिया। नया रन चलाने पर नतीजा यहाँ बदल जाएगा।' },
  proofTitle: { hinglish: 'Eval proof ({file})', english: 'Eval proof ({file})', hindi: 'Eval सबूत ({file})' },
  noRun: { hinglish: 'Abhi koi eval run nahi mila', english: 'No eval run found yet', hindi: 'अभी कोई eval रन नहीं मिला' },
  noRunSub: { hinglish: 'Eval runner chalane par result yahan dikhega (evals/results me JSON banta hai).', english: 'Run the eval runner and the result will appear here (a JSON file is created in evals/results).', hindi: 'Eval रनर चलाने पर नतीजा यहाँ दिखेगा (evals/results में JSON बनता है)।' },
  notePre: { hinglish: 'Eval me AI se asal sawal poochhe jate hain — ', english: 'Evals ask the AI real questions — ', hindi: 'Eval में AI से असली सवाल पूछे जाते हैं — ' },
  noteBold: { hinglish: 'galat price ya galat booking', english: 'a wrong price or a wrong booking', hindi: 'गलत कीमत या गलत बुकिंग' },
  notePost: { hinglish: ' turant pakad me aati hai.', english: ' gets caught at once.', hindi: ' तुरंत पकड़ में आती है।' },
  lastRun: { hinglish: 'Last run · {when}', english: 'Last run · {when}', hindi: 'आखिरी रन · {when}' },
  failedNoList: { hinglish: '{n} galat hain, par unki list nahi aayi', english: '{n} failed, but their list did not arrive', hindi: '{n} गलत हैं, पर उनकी सूची नहीं आई' },
  failedNoListSub: { hinglish: 'Sab pass nahi hai — list aane par yahan dikhegi. Dobara refresh karo.', english: 'This is not all-pass — the list will show here when it arrives. Refresh again.', hindi: 'सब पास नहीं है — सूची आने पर यहाँ दिखेगी। फिर रिफ़्रेश करें।' },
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
const num = (v: unknown): number | undefined => {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string' && v.trim() !== '') {
    const n = Number(v.replace(/[%\s]/g, ''));
    if (Number.isFinite(n)) return n;
  }
  return undefined;
};
const str = (v: unknown): string | undefined =>
  typeof v === 'string' && v.trim() !== '' ? v : typeof v === 'number' ? String(v) : undefined;

function isFailedItem(it: Obj): boolean {
  if (it.passed === false || it.pass === false || it.ok === false) return true;
  const st = str(pick(it, ['status', 'result', 'outcome']))?.toLowerCase();
  return st === 'fail' || st === 'failed' || st === 'wrong' || st === 'error';
}
function isPassedItem(it: Obj): boolean {
  if (it.passed === true || it.pass === true || it.ok === true) return true;
  const st = str(pick(it, ['status', 'result', 'outcome']))?.toLowerCase();
  return st === 'pass' || st === 'passed' || st === 'ok' || st === 'correct';
}

/** Pass-rate bar chaudi hoti hui bharti hai (web .progress.big). */
function PassBar({ pct }: { pct: number }) {
  const v = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const a = Animated.timing(v, {
      toValue: Math.min(100, Math.max(0, pct)),
      duration: 650,
      easing: Easing.bezier(0.2, 0.8, 0.3, 1),
      useNativeDriver: false,
    });
    a.start();
    return () => a.stop();
  }, [v, pct]);
  const width = v.interpolate({ inputRange: [0, 100], outputRange: ['0%', '100%'] });
  return (
    <View
      style={styles.progressTrack}
      accessibilityRole="progressbar"
      accessibilityValue={{ min: 0, max: 100, now: Math.round(pct) }}
    >
      <Animated.View style={{ width, height: '100%' }}>
        <Gradient colors={GRADIENTS.chip} style={styles.progressFill} />
      </Animated.View>
    </View>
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

export function EvalsScreen() {
  const { lang, t } = useI18n();
  const q = useQuery({
    queryKey: ['more', 'evals'],
    queryFn: () => apiRequest<Obj>('/evals'),
  });

  const d = useMemo(() => {
    const root = obj(q.data);
    // Web shape: {eval:{...}} · Contract shape: {items, summary}
    const ev = obj(pick(root, ['eval', 'summary', 'result', 'latest', 'run']));
    const src: Obj = Object.keys(ev).length ? ev : root;
    const items = arr(pick(root, ['items', 'results', 'cases']));
    const failedFromSrc = arr(pick(src, ['failed', 'failures', 'failed_cases', 'failed_items']));
    const failedItems = failedFromSrc.length
      ? failedFromSrc
      : items.filter(isFailedItem);
    const passedFromItems = items.filter(isPassedItem).length;
    const total =
      num(pick(src, ['total', 'total_cases', 'total_questions', 'count'])) ??
      (items.length ? items.length : undefined);
    const passed =
      num(pick(src, ['passed', 'passed_count', 'pass', 'correct'])) ??
      (items.length ? passedFromItems : undefined);
    const failedCount =
      num(pick(src, ['failed_count', 'failed_total', 'fail_count'])) ??
      (typeof src.failed === 'number' ? src.failed : undefined) ??
      (total !== undefined || items.length ? failedItems.length : undefined);
    const pctRaw = num(pick(src, ['pct', 'pass_pct', 'pass_rate', 'accuracy']));
    const pct =
      pctRaw !== undefined
        ? pctRaw <= 1 && pctRaw > 0
          ? Math.round(pctRaw * 100)
          : Math.round(pctRaw)
        : total && passed !== undefined
          ? Math.round((passed / total) * 100)
          : undefined;
    return {
      hasRun: total !== undefined || items.length > 0 || failedItems.length > 0,
      total,
      passed,
      failedCount,
      pct,
      handoffs: num(pick(src, ['handoffs', 'handoff_count', 'handoff_cases'])),
      file: str(pick(src, ['file', 'filename', 'source_file'])),
      raw: str(pick(src, ['raw', 'proof', 'output'])),
      when: str(pick(src, ['when', 'ran_at', 'last_run', 'created_at', 'finished_at'])),
      failedItems: failedItems.map((f, i) => ({
        key: `${str(pick(f, ['id', 'case_id', 'name'])) ?? 'fail'}-${i}`,
        id: str(pick(f, ['id', 'case_id', 'name', 'title'])),
        input: str(pick(f, ['input', 'question', 'prompt', 'message', 'case'])),
        reason: str(pick(f, ['reason', 'detail', 'error', 'expected', 'note'])),
      })),
    };
  }, [q.data]);

  const stat = (value: string, label: string, sub?: string, subRed?: boolean) => (
    <View style={styles.stat}>
      <Text style={styles.statValue}>{value}</Text>
      <Text style={styles.statLabel}>{label}</Text>
      {sub ? (
        <Text style={[styles.statSub, subRed && styles.statSubRed]} numberOfLines={2}>
          {sub}
        </Text>
      ) : null}
    </View>
  );

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle title={t('more.evals')} sub={tr(lang, L.sub)} />
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

      {q.data && !d.hasRun && d.raw ? (
        <FxSlide index={0}>
          <View style={styles.panel}>
            <Text style={styles.panelTitle}>
              {tr(lang, L.proofTitle, { file: d.file ?? '' })}
            </Text>
            <Text style={styles.raw} selectable>
              {d.raw}
            </Text>
          </View>
        </FxSlide>
      ) : null}

      {q.data && !d.hasRun && !d.raw ? (
        <EmptyCard big={tr(lang, L.noRun)} sub={tr(lang, L.noRunSub)} />
      ) : null}

      {q.data && d.hasRun ? (
        <>
          {d.when ? (
            <Text style={styles.whenLine}>{tr(lang, L.lastRun, { when: d.when })}</Text>
          ) : null}
          <FxSlide index={0}>
            <View style={styles.stats}>
              {stat(d.total === undefined ? '—' : String(d.total), tr(lang, L.total), d.file)}
              {stat(
                d.passed === undefined ? '—' : String(d.passed),
                tr(lang, L.passed),
                d.pct !== undefined
                  ? tr(lang, L.passPct, { pct: String(d.pct) })
                  : undefined,
              )}
              {stat(
                String(d.failedCount ?? d.failedItems.length),
                tr(lang, L.failed),
                (d.failedCount ?? d.failedItems.length) > 0
                  ? tr(lang, L.fixNeeded)
                  : tr(lang, L.allPass),
                (d.failedCount ?? d.failedItems.length) > 0,
              )}
            </View>
          </FxSlide>

          {d.pct !== undefined ? (
            <FxSlide index={1}>
              <View style={styles.panel}>
                <View style={styles.panelHead}>
                  <Text style={styles.panelTitle}>{tr(lang, L.passRate)}</Text>
                  <Text style={styles.panelAmt}>{d.pct}%</Text>
                </View>
                <PassBar pct={d.pct} />
                {d.handoffs !== undefined ? (
                  <Text style={styles.costLine}>
                    {tr(lang, L.handoffs, { n: '' }).trim()}{' '}
                    <Text style={styles.bold}>{d.handoffs}</Text>
                  </Text>
                ) : null}
              </View>
            </FxSlide>
          ) : null}

          <SectionHead title={tr(lang, L.failedTitle)} />
          {d.failedItems.length ? (
            <FxSlide index={2}>
              <View style={styles.rows}>
                {d.failedItems.map((f, i) => (
                  <View
                    key={f.key}
                    style={[styles.row, i < d.failedItems.length - 1 && styles.rowBorder]}
                  >
                    <View style={styles.rowMain}>
                      {f.id ? <Text style={styles.rowTitle}>{f.id}</Text> : null}
                      {f.input ? <Text style={styles.rowBody}>{f.input}</Text> : null}
                      {f.reason ? <Text style={styles.rowReason}>{f.reason}</Text> : null}
                    </View>
                    <Badge kind="bad" label={tr(lang, L.failedBadge)} />
                  </View>
                ))}
              </View>
            </FxSlide>
          ) : (d.failedCount ?? 0) > 0 ? (
            // Failed count hai par list nahi — "sab pass" jhooth
            // kabhi nahi (audit medium).
            <EmptyCard
              big={tr(lang, L.failedNoList, { n: String(d.failedCount) })}
              sub={tr(lang, L.failedNoListSub)}
            />
          ) : (
            <EmptyCard big={tr(lang, L.emptyAllPass)} sub={tr(lang, L.emptyAllPassSub)} />
          )}
        </>
      ) : null}

      {q.data ? (
        <BoldNote>
          {tr(lang, L.notePre)}
          <Text style={styles.bold}>{tr(lang, L.noteBold)}</Text>
          {tr(lang, L.notePost)}
        </BoldNote>
      ) : null}
    </ScreenScroll>
  );
}

export default EvalsScreen;

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  whenLine: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: '#45698C' },
  stats: { flexDirection: 'row', gap: 9 },
  stat: {
    flex: 1,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 12,
    minHeight: 96,
  },
  statValue: { fontFamily: fonts.bodyBold, fontSize: 24, color: colors.brandInk },
  statLabel: {
    fontFamily: fonts.bodySemi,
    fontSize: 11.5,
    color: colors.muted,
    marginTop: 3,
    lineHeight: 15,
  },
  statSub: {
    fontFamily: fonts.bodySemi,
    fontSize: 11,
    color: '#45698C',
    marginTop: 'auto',
    paddingTop: 5,
    lineHeight: 15,
  },
  statSubRed: { color: '#B91C1C' },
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
  },
  panelTitle: { flex: 1, fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandInk },
  panelAmt: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  progressTrack: {
    height: 10,
    borderRadius: 99,
    backgroundColor: colors.surface3,
    overflow: 'hidden',
    marginVertical: 12,
  },
  progressFill: { height: '100%', borderRadius: 99 },
  costLine: { fontFamily: fonts.bodyMedium, fontSize: 13.5, color: colors.ink2 },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 11, padding: 13 },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  rowMain: { flex: 1, gap: 2 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandInk },
  rowBody: { fontFamily: fonts.body, fontSize: 13, lineHeight: 18, color: colors.ink2 },
  rowReason: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 17, color: '#B45309' },
  raw: {
    fontFamily: fonts.body,
    fontSize: 12.5,
    lineHeight: 18,
    color: colors.ink2,
    marginTop: 10,
  },
});
