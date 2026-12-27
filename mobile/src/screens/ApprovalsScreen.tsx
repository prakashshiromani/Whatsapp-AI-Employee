// Approvals — web approvals.html jaisa poora: pending card par
// Approve/Reject asal backend se, high-discount par chetaavni +
// tick, injection par matlab wali line, khaali haalat me discount
// limit wala Settings button, neeche Decided section asal data se,
// pending line web jaisi saada grey.
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import {
  api,
  type ApprovalItem,
  type DecidedApproval,
} from '../api/client';
import { queryKeys } from '../cache/queryClient';
import {
  ActionSheet,
  displayName,
  refreshAfterAction,
  useActionError,
} from '../components/ActionUi';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  Ini,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  relTime,
  ScreenScroll,
  SectionHead,
} from '../components/DataUi';
import { FxButton, type FxButtonState } from '../components/FxButton';
import { useToast } from '../components/Toast';
import { useI18n } from '../i18n';
import { colors, fonts, radius } from '../theme';

export function ApprovalsScreen({
  onOpenSettings,
}: {
  onOpenSettings: () => void;
}) {
  const { t } = useI18n();
  const q = useQuery({ queryKey: queryKeys.approvals, queryFn: api.approvals });
  const items = q.data?.items ?? [];
  const decided = q.data?.decided ?? [];

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <PageTitle title={t('nav.approvals')} sub={t('approvals.subtitle')} />
      {q.data ? (
        <Text style={styles.pendingLine}>
          {q.data.total} {t('approvals.pending_word')}
        </Text>
      ) : null}
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <View style={styles.emptyWrap}>
          <EmptyCard big={t('approvals.empty')} sub={t('approvals.empty_sub')} />
          <Pressable
            onPress={onOpenSettings}
            accessibilityRole="button"
            accessibilityLabel={t('approvals.limit_link')}
            style={({ pressed }) => [styles.limitBtn, pressed && styles.pressed]}
          >
            <Text style={styles.limitText}>{t('approvals.limit_link')} ›</Text>
          </Pressable>
        </View>
      ) : null}
      {items.map((a, i) => (
        <FxSlide key={a.id} index={i}>
          <ApprovalCard item={a} />
        </FxSlide>
      ))}
      {decided.length ? (
        <View>
          <SectionHead title={t('approvals.decided')} />
          <View style={styles.rows}>
            {decided.map((d, i) => (
              <DecidedRow key={d.id} item={d} last={i === decided.length - 1} />
            ))}
          </View>
        </View>
      ) : null}
      <NoteLine icon="shield-checkmark-outline" text={t('approvals.note')} />
    </ScreenScroll>
  );
}

function DecidedRow({ item, last }: { item: DecidedApproval; last?: boolean }) {
  const { t } = useI18n();
  const label = item.is_injection
    ? t('approvals.injection_tag')
    : item.discount_inr !== null
      ? `${t('app.discount_word')} ${money(item.discount_inr)} — ${item.service_name ?? ''}`
      : `${t('app.discount_word')} — ${item.service_name ?? ''}`;
  const priceLine =
    item.list_price_inr !== null &&
    item.final_price_inr !== null &&
    item.discount_inr !== null
      ? t('approvals.decided_price_line', {
          service: item.service_name ?? '',
          list: item.list_price_inr.toLocaleString('en-IN'),
          amt: item.final_price_inr.toLocaleString('en-IN'),
          less: item.discount_inr.toLocaleString('en-IN'),
        })
      : null;
  const kind =
    item.status === 'approved'
      ? 'ok'
      : item.status === 'withdrawn'
        ? 'cold'
        : 'bad';
  return (
    <View style={[styles.decidedRow, !last && styles.rowBorder]}>
      <Ini name={item.customer_name} />
      <View style={styles.who}>
        <Text style={styles.name}>{displayName(item.customer_name)}</Text>
        <Text style={styles.sub}>
          {label} · {relTime(item.decided_at ?? item.created_at, t)}
        </Text>
        {priceLine ? <Text style={styles.sub}>{priceLine}</Text> : null}
        <View style={styles.decidedBadge}>
          <Badge kind={kind} label={t(`status.${item.status}`)} />
        </View>
      </View>
    </View>
  );
}

function ApprovalCard({ item }: { item: ApprovalItem }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [confirm, setConfirm] = useState<'approved' | 'rejected' | null>(null);
  const [state, setState] = useState<FxButtonState>('idle');
  const [tick, setTick] = useState(false);
  const high = !!item.high_discount;
  const injection = !!item.is_injection;
  const name = displayName(item.customer_name);
  const first = name.split(' ')[0] || name;
  const isDiscount = item.type === 'discount';
  const isRefund = (item.type ?? '').toLowerCase().includes('refund');
  const tagLabel = isDiscount
    ? t('app.discount_word')
    : injection
      ? t('approvals.injection_tag')
      : isRefund
        ? 'Refund'
        : 'Approval';
  const title =
    isDiscount && item.pct_off !== null && item.pct_off !== undefined
      ? t('approvals.discount_title_pct', {
          name: first,
          service: item.service_name ?? '',
          pct: String(item.pct_off),
        })
      : isDiscount && item.discount_inr
        ? t('approvals.discount_title_amt', {
            name: first,
            service: item.service_name ?? '',
            amt: String(item.discount_inr),
          })
        : isRefund && item.amount_inr
          ? t('approvals.refund_title', {
              name: first,
              amt: String(item.amount_inr),
            })
          : injection
            ? t('approvals.injection_title', { name: first })
            : name;
  const detail = isDiscount
    ? t('approvals.discount_body', { name: first }) +
      (item.starts_at ? ` · ${item.starts_at}` : '') +
      (item.superseded_from
        ? ` · ₹${item.superseded_from}`
        : '')
    : injection
      ? t('approvals.injection_body', { name: first }) +
        (item.attempts && item.attempts > 1
          ? ` · ${item.attempts}`
          : '')
      : (item.detail ?? '');
  const history =
    item.visit_count === undefined
      ? null
      : item.visit_count > 0
        ? t('approvals.history_visits', { n: String(item.visit_count) }) +
          (item.last_visit_at
            ? t('approvals.history_last', {
                when: new Date(item.last_visit_at).toLocaleDateString(
                  'en-IN',
                  { day: 'numeric', month: 'short' },
                ),
              })
            : '')
        : t('approvals.history_first');

  async function decide(decision: 'approved' | 'rejected') {
    if (state !== 'idle') return;
    setState('busy');
    try {
      const res = await api.approvalDecide(item.id, decision, tick);
      setState('success');
      const msg = res.customer_message_sent
        ? t(decision === 'approved' ? 'app.approved_sent' : 'app.rejected_sent')
        : res.note && /window/i.test(res.note)
          ? t('app.decided_window')
          : t('app.decided_saved');
      showToast(msg, 'approval');
      setTimeout(() => setState('idle'), 1600);
    } catch (e) {
      setState('idle');
      showToast(actionError(e), 'error');
    }
    refreshAfterAction(qc);
  }

  return (
    <View style={styles.card}>
      <View style={styles.top}>
        <Ini name={item.customer_name} />
        <View style={styles.who}>
          <Text style={styles.name}>{name}</Text>
          <Text style={styles.sub}>
            {t('approvals.whatsapp_line', { when: relTime(item.created_at, t) })}
            {history ? ` · ${history}` : ''}
          </Text>
        </View>
        <View style={styles.tag}>
          <Text style={styles.tagText}>{tagLabel}</Text>
        </View>
      </View>
      <Text style={styles.title}>{title}</Text>
      {detail ? <Text style={styles.detailText}>{detail}</Text> : null}
      {item.customer_message && (isDiscount || injection) ? (
        <View style={styles.evidence}>
          <Text style={styles.evidenceLabel}>{t('approvals.customer_wrote')}</Text>
          <Text style={styles.quote}>“{item.customer_message}”</Text>
        </View>
      ) : null}
      {injection ? (
        <Text style={styles.injectionMeaning}>
          {t('approvals.injection_meaning')}
        </Text>
      ) : null}
      {item.list_price_inr !== null && item.final_price_inr !== null ? (
        <>
          <View style={styles.priceRow}>
            <Text style={styles.oldPrice}>{money(item.list_price_inr)}</Text>
            <Ionicons name="arrow-forward" size={18} color={colors.muted} />
            <Text style={styles.newPrice}>{money(item.final_price_inr)}</Text>
            {item.discount_inr ? (
              <View style={styles.save}>
                <Text style={styles.saveText}>
                  {t('approvals.save_kam', {
                    amt: item.discount_inr.toLocaleString('en-IN'),
                  })}
                </Text>
              </View>
            ) : null}
          </View>
          <View style={styles.breakdown}>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('approvals.old_price')}</Text>
              <Text style={styles.breakValue}>{money(item.list_price_inr)}</Text>
            </View>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('app.discount_word')}</Text>
              <Text style={styles.breakValue}>
                −{money(item.discount_inr ?? 0)}
              </Text>
            </View>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('approvals.new_price')}</Text>
              <Text style={styles.breakValue}>{money(item.final_price_inr)}</Text>
            </View>
          </View>
          {item.discount_inr ? (
            <Text style={styles.youGet}>
              {t('approvals.you_get', {
                amt: String(item.final_price_inr),
                less: String(item.discount_inr),
              })}
              {' · '}
              {item.limit_over
                ? t('approvals.limit_over', {
                    limit: String(item.limit_inr ?? 500),
                    over: String(item.limit_over),
                  })
                : t('approvals.limit_within')}
            </Text>
          ) : null}
        </>
      ) : null}
      {high ? (
        <>
          <Text style={styles.highWarn}>
            {t('approvals.high_discount_warn', {
              pct: String(item.pct_off ?? 50),
            })}
          </Text>
          <Pressable
            onPress={() => setTick((v) => !v)}
            accessibilityRole="checkbox"
            accessibilityState={{ checked: tick }}
            accessibilityLabel={t('approvals.high_discount_confirm')}
            style={styles.tickRow}
          >
            <View style={[styles.checkbox, tick && styles.checkboxOn]}>
              {tick ? <Ionicons name="checkmark" size={16} color="#fff" /> : null}
            </View>
            <Text style={styles.tickText}>
              {t('approvals.high_discount_confirm')}
            </Text>
          </Pressable>
        </>
      ) : null}
      <View style={styles.expiry}>
        <Ionicons name="time-outline" size={16} color="#B45309" />
        <Text style={styles.expiryText}>{expiryText(item.expires_at, t)}</Text>
      </View>
      <View style={styles.actionRow}>
        <FxButton
          variant="confirm"
          state={state}
          disabled={high && !tick}
          onPress={() => setConfirm('approved')}
          accessibilityLabel={t('approvals.approve')}
          outerStyle={styles.approveOuter}
          style={{
            ...styles.approveBtn,
            backgroundColor: high && !tick ? '#9DB8A6' : '#15803D',
          }}
          successContent={
            <>
              <Ionicons name="checkmark" size={19} color="#15803D" />
              <Text style={styles.approveSuccessText}>
                {t('approvals.approve')}
              </Text>
            </>
          }
        >
          <Ionicons name="checkmark" size={19} color="#fff" />
          <Text style={styles.approveText}>{t('approvals.approve')}</Text>
        </FxButton>
        <Pressable
          onPress={() => setConfirm('rejected')}
          disabled={state !== 'idle'}
          accessibilityRole="button"
          accessibilityLabel={t('approvals.reject')}
          style={({ pressed }) => [
            styles.rejectBtn,
            pressed && styles.rejectPressed,
          ]}
        >
          <Ionicons name="close" size={19} color="#DC2626" />
          <Text style={styles.rejectText}>{t('approvals.reject')}</Text>
        </Pressable>
      </View>
      <ActionSheet
        visible={confirm !== null}
        title={
          confirm === 'approved'
            ? t(
                injection
                  ? 'approvals.injection_confirm_approve'
                  : 'approvals.confirm_approve',
              )
            : t(
                injection
                  ? 'approvals.injection_confirm_reject'
                  : 'approvals.confirm_reject',
              )
        }
        cancelLabel={t('common.confirm_no')}
        onClose={() => setConfirm(null)}
        options={
          confirm
            ? [
                {
                  label:
                    confirm === 'approved'
                      ? t('approvals.approve')
                      : t('approvals.reject'),
                  danger: confirm === 'rejected',
                  onPress: () => void decide(confirm),
                },
              ]
            : []
        }
      />
    </View>
  );
}

function expiryText(
  iso: string | null,
  t: (key: string, vars?: Record<string, string>) => string,
): string {
  if (!iso) return t('app.expires_soon');
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 0) return t('app.expires_soon');
  const mins = Math.round(ms / 60000);
  const when =
    mins < 60
      ? `${mins} min`
      : mins < 1440
        ? `${Math.round(mins / 60)} hr`
        : `${Math.round(mins / 1440)} d`;
  return t('app.expires_in_rel', { when });
}

const styles = StyleSheet.create({
  pendingLine: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#45698C' },
  emptyWrap: { gap: 12, alignItems: 'center' },
  limitBtn: {
    minHeight: 48,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 18,
  },
  limitText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  decidedRow: {
    flexDirection: 'row',
    gap: 11,
    padding: 14,
    alignItems: 'flex-start',
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  decidedBadge: { flexDirection: 'row', marginTop: 7 },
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
  tag: {
    backgroundColor: '#FEF3D8',
    borderRadius: 999,
    paddingVertical: 5,
    paddingHorizontal: 10,
  },
  tagText: {
    fontFamily: fonts.bodyBold,
    fontSize: 11,
    letterSpacing: 0.7,
    textTransform: 'uppercase',
    color: '#B45309',
  },
  title: { fontFamily: fonts.bodyBold, fontSize: 17, lineHeight: 23, color: colors.brandInk },
  evidence: {
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
    gap: 4,
  },
  evidenceLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: 11,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: '#45698C',
  },
  quote: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 21, color: colors.ink2 },
  injectionMeaning: {
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#92400E',
    backgroundColor: '#FEF3D8',
    borderRadius: 12,
    padding: 12,
    overflow: 'hidden',
  },
  priceRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  oldPrice: {
    fontFamily: fonts.bodySemi,
    fontSize: 16,
    color: '#45698C',
    textDecorationLine: 'line-through',
  },
  newPrice: { fontFamily: fonts.bodyBold, fontSize: 22, color: colors.brandInk },
  save: { backgroundColor: '#FEF3D8', borderRadius: 999, paddingVertical: 4, paddingHorizontal: 10 },
  saveText: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#B45309' },
  youGet: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#15803D' },
  highWarn: {
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#7F1D1D',
  },
  tickRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    minHeight: 52,
    backgroundColor: '#FDECEC',
    borderWidth: 1,
    borderColor: '#F3C2C2',
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
  },
  checkbox: {
    width: 24,
    height: 24,
    borderRadius: 7,
    borderWidth: 2,
    borderColor: '#DC2626',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: '#fff',
  },
  checkboxOn: { backgroundColor: '#DC2626' },
  tickText: {
    flex: 1,
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    lineHeight: 18,
    color: '#7F1D1D',
  },
  detailText: {
    fontFamily: fonts.body,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#45698C',
  },
  breakdown: {
    flexDirection: 'row',
    gap: 10,
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
  },
  breakCol: { flex: 1, gap: 2 },
  breakLabel: {
    fontFamily: fonts.bodySemi,
    fontSize: 11,
    letterSpacing: 0.5,
    textTransform: 'uppercase',
    color: '#45698C',
  },
  breakValue: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  expiry: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  expiryText: { fontFamily: fonts.bodySemi, fontSize: 13, color: '#B45309' },
  actionRow: { flexDirection: 'row', gap: 10 },
  approveOuter: { flex: 1.25 },
  approveBtn: {
    minHeight: 52,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 7,
    overflow: 'hidden',
  },
  approveEnabled: { backgroundColor: '#15803D' },
  approveDisabled: { backgroundColor: '#9DB8A6' },
  approveText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#fff' },
  approveSuccessText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#15803D' },
  rejectBtn: {
    flex: 1,
    minHeight: 52,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 7,
  },
  rejectPressed: { backgroundColor: '#FDECEC' },
  rejectText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#DC2626' },
});
