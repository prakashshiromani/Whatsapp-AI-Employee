// More menu — web more.html + i18n.py ke shabd, teeno bhasha me.
// Language chips asal kaam karte hain: dabate hi poori app badalti
// hai, choice save rehti hai, selected chip gradient blue hai.
// Sound toggle web jaisa: default ON, choice save, on karne par
// success sound bajta hai. Logout asal hai (Step 2).
import { Ionicons } from '@expo/vector-icons';
import { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';

import { ConfirmPopup } from '../components/ConfirmPopup';
import { Gradient, GRADIENTS } from '../components/Gradient';
import { HelpBotLogo } from '../components/HelpBotLogo';
import { FxSlide } from '../components/fx';
import { useToast } from '../components/Toast';
import { useSession } from '../auth/session';
import { categoryWords, LANGS, translateIn, useI18n } from '../i18n';
import { api } from '../api/client';
import { isSoundOn, setSoundOn } from '../sound';
import { colors, fonts, icon, radius, shadow, touch, type } from '../theme';

export type MoreItem = { key: string; titleKey: string; icon: keyof typeof Ionicons.glyphMap };

type MoreRow = MoreItem & { subKey: string; tint: string; tintInk: string };

const GROUPS: { labelKey: string; items: MoreRow[] }[] = [
  {
    labelKey: 'more.group_daily',
    items: [
      { key: 'helpbot', titleKey: 'help.title', subKey: 'help.more_sub', icon: 'sparkles-outline', tint: '#E0F2FE', tintInk: '#0369A1' },
      { key: 'handoffs', titleKey: 'more.handoffs', subKey: 'more.handoffs_sub', icon: 'people-outline', tint: '#FCE7F3', tintInk: '#9D174D' },
      { key: 'services', titleKey: 'nav.services', subKey: 'more.services_sub', icon: 'pricetag-outline', tint: '#FEF3C7', tintInk: '#92400E' },
      { key: 'documents', titleKey: 'more.documents', subKey: 'more.documents_sub', icon: 'document-text-outline', tint: '#E0F2FE', tintInk: '#075985' },
    ],
  },
  {
    labelKey: 'more.group_check',
    items: [
      { key: 'report', titleKey: 'more.report', subKey: 'more.report_sub', icon: 'bar-chart-outline', tint: '#DBEAFE', tintInk: '#14509E' },
      { key: 'evals', titleKey: 'more.evals', subKey: 'more.evals_sub', icon: 'clipboard-outline', tint: '#EDE9FE', tintInk: '#5B21B6' },
      { key: 'security', titleKey: 'more.security', subKey: 'more.security_sub', icon: 'shield-checkmark-outline', tint: '#CCFBF1', tintInk: '#115E59' },
      { key: 'testchat', titleKey: 'more.test_chat', subKey: 'more.test_chat_sub', icon: 'chatbubble-outline', tint: '#E7F6EC', tintInk: '#166534' },
    ],
  },
  {
    labelKey: 'more.group_account',
    items: [
      { key: 'settings', titleKey: 'more.settings', subKey: 'more.settings_sub', icon: 'settings-outline', tint: '#EFF6FF', tintInk: '#0369A1' },
      { key: 'setup', titleKey: 'more.setup_again', subKey: 'more.setup_again_sub', icon: 'refresh-circle-outline', tint: '#FDEADD', tintInk: '#9A3412' },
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
  const isOwner = state.status === 'signedIn' && state.role === 'owner';
  // Team ko sirf roz ka kaam: Handoff, price list (badlav nahi),
  // Settings (sirf apna password). Help Bot, Documents, Report,
  // Evals, Security, Test Chat, Review setup owner ke hain.
  const teamKeys = ['handoffs', 'services', 'settings'];
  const groups = GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => isOwner || teamKeys.includes(item.key)),
  })).filter((group) => group.items.length > 0);
  const biz = state.status === 'signedIn' ? state.business : null;
  const cat = categoryWords(biz?.business_type ?? biz?.type, lang);
  const [sound, setSound] = useState(true);
  const [logoutOpen, setLogoutOpen] = useState(false);

  useEffect(() => {
    isSoundOn().then(setSound).catch(() => undefined);
  }, []);

  // Logout confirm — bada safed Alert nahi, wahi professional
  // centred modal jo poori app me hai (ConfirmPopup).
  const confirmLogout = () => setLogoutOpen(true);

  let rowIndex = 0;
  return (
    <>
    <ScrollView style={styles.root} contentContainerStyle={styles.sheet} removeClippedSubviews>
      <Text style={styles.head}>{t('more.title')}</Text>
      {groups.map((group) => (
        <View key={group.labelKey}>
          <Text style={styles.groupLabel}>{t(group.labelKey)}</Text>
          <View style={styles.groupCard}>
            {group.items.map((item, i) => (
              <FxSlide key={item.key} index={rowIndex++}>
                {i > 0 ? <View style={styles.separator} /> : null}
                <Pressable
                  onPress={() => onOpen(item)}
                  accessibilityRole="button"
                  accessibilityLabel={item.key === 'services' ? cat.services : t(item.titleKey)}
                  style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
                >
                  <View style={[styles.iconBox, { backgroundColor: item.tint }]}>
                    {item.key === 'helpbot' ? (
                      <HelpBotLogo size={26} variant="plain" />
                    ) : (
                      <Ionicons name={item.icon} size={icon.md} color={item.tintInk} />
                    )}
                  </View>
                  <View style={styles.main}>
                    <Text style={styles.title}>{item.key === 'services' ? cat.services : t(item.titleKey)}</Text>
                    <Text style={styles.sub}>
                      {!isOwner && item.key === 'services'
                        ? t('team.services_sub')
                        : !isOwner && item.key === 'settings'
                          ? t('team.settings_sub')
                          : t(item.subKey)}
                    </Text>
                  </View>
                  <Ionicons name="chevron-forward" size={17} color={colors.faint} />
                </Pressable>
              </FxSlide>
            ))}
          </View>
        </View>
      ))}

      <Text style={styles.groupLabel}>{t('settings.ui_language')}</Text>
      <View style={styles.groupCard}>
        <View style={styles.chipRow}>
          {LANGS.map((option) => {
            const active = lang === option.value;
            return (
              <Pressable
                key={option.value}
                hitSlop={6}
                onPress={() => {
                  setLang(option.value);
                  // Backend me bhi save (audit 29) — web wali hi
                  // setting; fail ho to app bhasha phir bhi badlegi,
                  // agli login par backend wali aayegi. Team par
                  // backend save nahi (business setting owner ki hai),
                  // bhasha sirf is phone par badlegi.
                  if (isOwner) {
                    void api.setUiLanguage(option.value).catch(() => undefined);
                  }
                  // Toast nayi bhasha me (audit low).
                  showToast(translateIn(option.value, 'msg.language_changed'));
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
        <View style={styles.separator} />
        <View style={styles.row}>
          <View style={[styles.iconBox, styles.iconBoxBlue]}>
            <Ionicons
              name={sound ? 'volume-high-outline' : 'volume-mute-outline'}
              size={icon.md}
              color={colors.accentDeep}
            />
          </View>
          <View style={styles.main}>
            <Text style={styles.title}>{t('audit.sound')}</Text>
            <Text style={styles.sub}>{sound ? t('audit.on') : t('audit.off')}</Text>
          </View>
          <Switch
            value={sound}
            onValueChange={(value) => {
              setSound(value);
              void setSoundOn(value);
            }}
            trackColor={{ false: colors.switchOff, true: colors.brand }}
            thumbColor="#fff"
            accessibilityLabel={t('audit.sound')}
          />
        </View>
      </View>

      {/* Account + Log out sabse neeche, alag group me — danger
          action baaki rows me ghula nahi (grouped-list usool). */}
      <View style={styles.logoutSec}>
        {user ? (
          <Text style={styles.accountLine}>
            {user.username} · {user.role === 'owner' ? t('doc.owner_only_b') : t('audit.team')}
          </Text>
        ) : null}
        <View style={styles.groupCard}>
          <Pressable
            onPress={confirmLogout}
            accessibilityRole="button"
            accessibilityLabel={t('more.logout')}
            style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
          >
            <View style={[styles.iconBox, styles.iconBoxDanger]}>
              <Ionicons name="log-out-outline" size={icon.md} color={colors.bad} />
            </View>
            <View style={styles.main}>
              <Text style={[styles.title, styles.titleDanger]}>{t('more.logout')}</Text>
              <Text style={styles.sub}>{t('more.logout_sub')}</Text>
            </View>
          </Pressable>
        </View>
      </View>
    </ScrollView>
    <ConfirmPopup
      visible={logoutOpen}
      icon="log-out-outline"
      title={`${t('more.logout')}?`}
      message={t('logout.confirm')}
      confirmLabel={t('more.logout')}
      cancelLabel={t('common.confirm_no')}
      danger
      onConfirm={() => {
        setLogoutOpen(false);
        onLogout();
      }}
      onCancel={() => setLogoutOpen(false)}
    />
    </>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  // Baaki screens jaisa hi kinara (16) aur maxWidth — pehle 94%
  // wali badi safed sheet thi, jo doosri screens se alag lagti thi.
  sheet: {
    padding: 16,
    paddingBottom: 96,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
  },
  // Baaki screens ka PageTitle (Playfair 26) — More ka title bhi wahi.
  head: {
    fontFamily: fonts.heading,
    fontSize: type.h1,
    color: colors.brandInk,
    letterSpacing: -0.2,
    marginBottom: 2,
  },
  groupLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: 12,
    letterSpacing: 1,
    textTransform: 'uppercase',
    color: colors.muted,
    marginTop: 20,
    marginHorizontal: 4,
    marginBottom: 8,
  },
  groupCard: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.lg,
    overflow: 'hidden',
    ...shadow.card,
  },
  // Hairline icon ke baad se shuru — grouped list ki pehchan.
  separator: {
    height: 1,
    backgroundColor: colors.line,
    marginLeft: 14 + 38 + 12,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingHorizontal: 14,
    paddingVertical: 10,
    minHeight: 62,
  },
  rowPressed: { backgroundColor: colors.surface2 },
  iconBox: {
    width: 38,
    height: 38,
    borderRadius: 11,
    alignItems: 'center',
    justifyContent: 'center',
  },
  iconBoxBlue: { backgroundColor: colors.surface2 },
  iconBoxDanger: { backgroundColor: colors.badBg },
  main: { flex: 1, gap: 1 },
  title: { fontFamily: fonts.bodyBold, fontSize: type.title, color: colors.ink2 },
  titleDanger: { color: colors.bad },
  sub: { fontFamily: fonts.bodyMedium, fontSize: type.caption, color: colors.muted },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, padding: 14, paddingBottom: 4 },
  chip: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    minHeight: touch.min,
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 13,
  },
  // Web .more-lang-chips selected: gradient 135deg #4db2f0 -> #1d7fe0,
  // border transparent, shadow 0 4px 12px rgba(29,127,224,.22).
  chipActive: {
    borderWidth: 1,
    borderColor: 'transparent',
    borderRadius: radius.md,
    minHeight: touch.min,
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 13,
  }, // elevation nahi: Android chaukor shadow-box
  chipPressed: { transform: [{ scale: 0.96 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.ink2 },
  chipTextActive: { fontFamily: fonts.bodyBold, fontSize: type.small, color: '#fff' },
  logoutSec: { marginTop: 20 },
  accountLine: {
    fontFamily: fonts.bodyBold,
    fontSize: 12,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: colors.muted,
    marginHorizontal: 4,
    marginBottom: 8,
  },
  note: {
    fontFamily: fonts.body,
    fontSize: type.caption,
    lineHeight: 18,
    color: colors.muted,
    paddingHorizontal: 14,
    paddingBottom: 12,
    marginTop: 6,
  },
});
