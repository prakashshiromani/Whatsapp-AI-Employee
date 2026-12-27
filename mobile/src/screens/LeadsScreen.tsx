// Leads — web leads.html jaisa: count line, garam pehle, stage chip,
// badge, Open WhatsApp asal linking (wa.me + web wala prefill),
// neeche Orders, badge wali note line.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { Linking, StyleSheet, Text, View } from 'react-native';

import { api } from '../api/client';
import { queryKeys } from '../cache/queryClient';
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
  type BadgeKind,
} from '../components/DataUi';
import { FxButton } from '../components/FxButton';
import { useI18n } from '../i18n';
import { colors, fonts, radius } from '../theme';

export function LeadsScreen() {
  const { t } = useI18n();
  const q = useQuery({ queryKey: queryKeys.leads, queryFn: api.leads });
  const items = q.data?.items ?? [];
  const orders = q.data?.orders ?? [];

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <PageTitle title={t('nav.leads')} sub={t('leads.sub')} />
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <EmptyCard big={t('leads.empty')} sub={t('leads.empty_sub')} />
      ) : null}
      {items.length ? (
        <>
          <Text style={styles.countLine}>
            {t('leads.count_line', {
              total: String(q.data?.total ?? items.length),
              hot: String(q.data?.hot_count ?? 0),
            })}
          </Text>
          <View style={styles.rows}>
            {items.map((lead, i) => {
              const phone = lead.customer_phone.replace(/[^\d]/g, '');
              const prefill = encodeURIComponent(
                t('leads.wa_prefill', { interest: lead.interest }),
              );
              return (
                <FxSlide key={lead.id} index={i}>
                  <View style={[styles.row, i < items.length - 1 && styles.rowBorder]}>
                    <Ini name={lead.customer_name} />
                    <View style={styles.who}>
                      <Text style={styles.name} numberOfLines={1}>
                        {lead.customer_name}
                      </Text>
                      <Text style={styles.sub} numberOfLines={1}>
                        {lead.interest}
                      </Text>
                      <View style={styles.stageRow}>
                        <View style={styles.stageChip}>
                          <Text style={styles.stageText}>
                            {t(`leads.stage_${lead.stage}`)}
                          </Text>
                        </View>
                        <Text style={styles.when}>{relTime(lead.created_at, t)}</Text>
                      </View>
                    </View>
                    <View style={styles.side}>
                      <Badge kind={lead.score as BadgeKind} label={t(`leads.score_${lead.score}`)} />
                      {/* Tap ripple style (FAROS reel) */}
                      <FxButton
                        variant="spotlight"
                        onPress={() =>
                          void Linking.openURL(`https://wa.me/${phone}?text=${prefill}`)
                        }
                        accessibilityLabel={`${t('leads.open_whatsapp')} — ${lead.customer_name}`}
                        style={styles.waBtn}
                      >
                        <Ionicons name="logo-whatsapp" size={16} color="#075E54" />
                        <Text style={styles.waText}>{t('leads.open_whatsapp')}</Text>
                      </FxButton>
                    </View>
                  </View>
                </FxSlide>
              );
            })}
          </View>
        </>
      ) : null}
      {orders.length ? (
        <>
          <SectionHead
            title={t('leads.orders')}
            right={t('leads.orders_count', { n: String(orders.length) })}
          />
          <View style={styles.rows}>
            {orders.map((o, i) => (
              <View
                key={o.id}
                style={[styles.row, i < orders.length - 1 && styles.rowBorder]}
              >
                <Ini name={o.customer_name} />
                <View style={styles.who}>
                  <Text style={styles.name} numberOfLines={1}>
                    {o.customer_name}
                  </Text>
                  <Text style={styles.sub} numberOfLines={1}>
                    {o.items_text} · {relTime(o.created_at, t)}
                  </Text>
                </View>
                <View style={styles.side}>
                  <Text style={styles.orderTotal}>{money(o.total_inr)}</Text>
                  <Badge kind="cold" label={o.status} />
                </View>
              </View>
            ))}
          </View>
        </>
      ) : null}
      <NoteLine
        text={`${t('leads.score_note_bold')}${t('leads.score_note_post')}`}
      />
    </ScreenScroll>
  );
}

const styles = StyleSheet.create({
  countLine: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: '#45698C' },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, padding: 13, minHeight: 72 },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  who: { flex: 1 },
  name: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandInk },
  sub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  stageRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 5 },
  stageChip: {
    backgroundColor: colors.accentSoft,
    borderRadius: 999,
    paddingVertical: 2,
    paddingHorizontal: 9,
  },
  stageText: { fontFamily: fonts.bodyBold, fontSize: 11.5, color: colors.brandDeep },
  when: { fontFamily: fonts.body, fontSize: 12, color: '#45698C' },
  side: { alignItems: 'flex-end', gap: 8 },
  waBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 44,
    paddingHorizontal: 12,
    borderRadius: 11,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  waText: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandDeep },
  orderTotal: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
});
