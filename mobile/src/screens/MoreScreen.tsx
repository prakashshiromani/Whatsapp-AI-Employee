// More menu — web more.html + i18n.py ke shabd, teeno bhasha me.
// Language chips asal kaam karte hain: dabate hi poori app badalti
// hai, choice save rehti hai, selected chip gradient blue hai.
// Sound toggle web jaisa: default ON, choice save, on karne par
// success sound bajta hai. Logout asal hai (Step 2).
import { Ionicons } from '@expo/vector-icons';
import { useEffect, useState } from 'react';
import { Alert, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { Gradient, GRADIENTS } from '../components/Gradient';
import { FxSlide } from '../components/fx';
import { useToast } from '../components/Toast';
import { useSession } from '../auth/session';
import { LANGS, useI18n } from '../i18n';
import { isSoundOn, setSoundOn } from '../sound';
import { colors, fonts, radius } from '../theme';

export type MoreItem = { key: string; titleKey: string; icon: keyof typeof Ionicons.glyphMap };

const GROUPS: { labelKey: string; items: (MoreItem & { subKey: string })[] }[] = [
  {
    labelKey: 'more.group_daily',
    items: [
      { key: 'handoffs', titleKey: 'more.handoffs', subKey: 'more.handoffs_sub', icon: 'people-outline' },
      { key: 'services', titleKey: 'nav.services', subKey: 'more.services_sub', icon: 'pricetag-outline' },
      { key: 'documents', titleKey: 'more.documents', subKey: 'more.documents_sub', icon: 'document-text-outline' },
    ],
  },
  {
    labelKey: 'more.group_check',
    items: [
      { key: 'report', titleKey: 'more.report', subKey: 'more.report_sub', icon: 'bar-chart-outline' },
      { key: 'evals', titleKey: 'more.evals', subKey: 'more.evals_sub', icon: 'clipboard-outline' },
      { key: 'security', titleKey: 'more.security', subKey: 'more.security_sub', icon: 'shield-checkmark-outline' },
      { key: 'testchat', titleKey: 'more.test_chat', subKey: 'more.test_chat_sub', icon: 'chatbubble-outline' },
    ],
  },
  {
    labelKey: 'more.group_account',
    items: [
      { key: 'settings', titleKey: 'more.settings', subKey: 'more.settings_sub', icon: 'settings-outline' },
      { key: 'setup', titleKey: 'more.setup_again', subKey: 'more.setup_again_sub', icon: 'shield-outline' },
    ],
  },
];

export function MoreScreen({
  onOpen,
  onLogout,
}: {
  onOpen: (item: MoreItem) => void;
  onLogout: () => void;
}) {
  const { lang, setLang, t } = useI18n();
  const { showToast } = useToast();
  const { state } = useSession();
  const user = state.status === 'signedIn' ? state.user : null;
  const [sound, setSound] = useState(true);

  useEffect(() => {
    isSoundOn().then(setSound).catch(() => undefined);
  }, []);

  const confirmLogout = () => {
    Alert.alert(t('more.logout'), t('logout.confirm'), [
      { text: t('common.confirm_no'), style: 'cancel' },
      { text: t('more.logout'), style: 'destructive', onPress: onLogout },
    ]);
  };

  let rowIndex = 0;
  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.sheet} removeClippedSubviews>
      <Text style={styles.head}>{t('more.title')}</Text>
      {GROUPS.map((group) => (
        <View key={group.labelKey}>
          <Text style={styles.groupLabel}>{t(group.labelKey)}</Text>
          {group.items.map((item) => (
            <FxSlide key={item.key} index={rowIndex++}>
              <Pressable
                onPress={() => onOpen(item)}
                accessibilityRole="button"
                accessibilityLabel={t(item.titleKey)}
                style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
              >
                <View style={styles.iconBox}>
                  <Ionicons name={item.icon} size={19} color={colors.accentDeep} />
                </View>
                <View style={styles.main}>
                  <Text style={styles.title}>{t(item.titleKey)}</Text>
                  <Text style={styles.sub}>{t(item.subKey)}</Text>
                </View>
                <Ionicons name="chevron-forward" size={18} color={colors.faint} />
              </Pressable>
            </FxSlide>
          ))}
        </View>
      ))}

      <Text style={styles.groupLabel}>{t('settings.ui_language')}</Text>
      <View style={styles.chipRow}>
        {LANGS.map((option) => {
          const active = lang === option.value;
          return (
            <Pressable
              key={option.value}
              onPress={() => {
                setLang(option.value);
                // Toast nayi bhasha me — shabd seedha chune hue lang se.
                showToast(
                  option.value === 'hindi'
                    ? 'भाषा बदल गई'
                    : option.value === 'hinglish'
                      ? 'Bhasha badal gayi'
                      : 'Language changed',
                );
              }}
              accessibilityRole="button"
              accessibilityLabel={option.label}
              accessibilityState={{ selected: active }}
              style={({ pressed }) => [pressed && styles.chipPressed]}
            >
              {active ? (
                <Gradient colors={GRADIENTS.chip} style={styles.chipActive}>
                  <Text style={styles.chipTextActive}>{option.label}</Text>
                </Gradient>
              ) : (
                <View style={styles.chip}>
                  <Text style={styles.chipText}>{option.label}</Text>
                </View>
              )}
            </Pressable>
          );
        })}
      </View>
      <Text style={styles.note}>{t('settings.ui_language_note')}</Text>

      <View style={styles.row}>
        <View style={styles.iconBox}>
          <Ionicons name={sound ? 'volume-high-outline' : 'volume-mute-outline'} size={19} color={colors.accentDeep} />
        </View>
        <View style={styles.main}>
          <Text style={styles.title}>Sound</Text>
          <Text style={styles.sub}>{sound ? 'On' : 'Off'}</Text>
        </View>
        <Switch
          value={sound}
          onValueChange={(value) => {
            setSound(value);
            void setSoundOn(value);
          }}
          trackColor={{ false: '#D4D4D8', true: colors.brand }}
          thumbColor="#fff"
          accessibilityLabel="Sound"
        />
      </View>

      {/* Web .more-logout-sec: upar account line, neeche Log out,
          beech me divider — extra detail nahi. */}
      <View style={styles.logoutSec}>
        {user ? (
          <Text style={styles.accountLine}>
            {user.username} · {user.role === 'owner' ? 'Owner' : 'Team'}
          </Text>
        ) : null}
        <Pressable
          onPress={confirmLogout}
        accessibilityRole="button"
          accessibilityLabel={t('more.logout')}
          style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      >
        <View style={styles.iconBox}>
          <Ionicons name="log-out-outline" size={19} color={colors.accentDeep} />
        </View>
          <View style={styles.main}>
            <Text style={styles.title}>{t('more.logout')}</Text>
            <Text style={styles.sub}>{t('more.logout_sub')}</Text>
          </View>
        </Pressable>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  sheet: {
    backgroundColor: colors.surface,
    borderRadius: 20,
    borderWidth: 1,
    borderColor: colors.line,
    marginVertical: 12,
    padding: 14,
    width: '94%',
    maxWidth: 560,
    alignSelf: 'center',
  },
  head: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk, marginHorizontal: 4, marginBottom: 2 },
  groupLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: 11.5,
    letterSpacing: 0.8,
    textTransform: 'uppercase',
    color: colors.muted,
    marginTop: 16,
    marginHorizontal: 6,
    marginBottom: 2,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderRadius: radius.card,
    padding: 10,
    minHeight: 58,
  },
  rowPressed: { backgroundColor: colors.surface2, transform: [{ scale: 0.99 }] },
  iconBox: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  main: { flex: 1, gap: 1 },
  title: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.ink2 },
  sub: { fontFamily: fonts.bodyMedium, fontSize: 12.5, color: colors.muted },
  chipRow: { flexDirection: 'row', gap: 8, marginHorizontal: 6, marginTop: 8 },
  chip: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    borderRadius: 12,
    minHeight: 44,
    justifyContent: 'center',
    paddingHorizontal: 18,
  },
  // Web .more-lang-chips selected: gradient 135deg #4db2f0 -> #1d7fe0,
  // border transparent, shadow 0 4px 12px rgba(29,127,224,.22).
  chipActive: {
    borderWidth: 1,
    borderColor: 'transparent',
    borderRadius: 12,
    minHeight: 44,
    justifyContent: 'center',
    paddingHorizontal: 18,
    shadowColor: colors.brand,
    shadowOpacity: 0.22,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  chipPressed: { transform: [{ scale: 0.96 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: colors.ink2 },
  chipTextActive: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#fff' },
  logoutSec: {
    borderTopWidth: 1,
    borderTopColor: colors.line,
    marginTop: 12,
    paddingTop: 8,
  },
  accountLine: {
    fontFamily: fonts.bodyBold,
    fontSize: 13,
    color: colors.muted,
    marginHorizontal: 6,
    marginTop: 4,
    marginBottom: 2,
  },
  note: {
    fontFamily: fonts.body,
    fontSize: 12.5,
    lineHeight: 18,
    color: colors.muted,
    marginHorizontal: 6,
    marginTop: 8,
  },
});
