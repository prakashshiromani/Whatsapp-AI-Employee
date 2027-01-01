// Step 4 write action ke saajhe hisse: web jaisa confirm dialog,
// ... menu wali sheet, error code se sahi bhasha wala message,
// aur action ke baad cache taaza karna.
// Error mapping saaf hai: server ka code hi tay karega message,
// server slow ho to wrong-password jaisi galat baat kabhi nahi.
import { Ionicons } from '@expo/vector-icons';
import type { QueryClient } from '@tanstack/react-query';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { ApiError } from '../api/client';
import { translateIn, useI18n, type Lang } from '../i18n';
import { colors, fonts, icon, radius, shadow, touch, type } from '../theme';

export interface SheetOption {
  label: string;
  icon?: keyof typeof Ionicons.glyphMap;
  danger?: boolean;
  onPress: () => void;
}

/** Do roop, ek hi API:
 *  - Confirm (sirf 1 option + cancel): web jaisa beech-me-aane-wala
 *    popup — "Sure?" title, saaf line, [Yes] [No] side-by-side
 *    (Prakash point 14, 27 Dec: neeche wala sheet ganda laga).
 *  - Menu (2+ options): neeche wali sheet, grab handle ke saath. */
export function ActionSheet({
  visible,
  title,
  message,
  options,
  cancelLabel,
  onClose,
}: {
  visible: boolean;
  title: string;
  message?: string;
  options: SheetOption[];
  cancelLabel: string;
  onClose: () => void;
}) {
  const isConfirm = options.length === 1;
  if (isConfirm) {
    const opt = options[0];
    return (
      <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
        <Pressable style={styles.centerBackdrop} onPress={onClose} accessibilityLabel={cancelLabel}>
          <Pressable style={styles.dialog} onPress={() => undefined}>
            <Text style={styles.title}>{title}</Text>
            {message ? <Text style={styles.message}>{message}</Text> : null}
            <View style={styles.dialogBtns}>
              <Pressable
                onPress={() => {
                  onClose();
                  opt.onPress();
                }}
                accessibilityRole="button"
                accessibilityLabel={opt.label}
                hitSlop={6}
                style={({ pressed }) => [
                  styles.dialogBtn,
                  opt.danger ? styles.dialogBtnDanger : styles.dialogBtnPrimary,
                  pressed && styles.dialogBtnPressed,
                ]}
              >
                <Text style={styles.dialogBtnTextLight}>{opt.label}</Text>
              </Pressable>
              <Pressable
                onPress={onClose}
                accessibilityRole="button"
                accessibilityLabel={cancelLabel}
                hitSlop={6}
                style={({ pressed }) => [
                  styles.dialogBtn,
                  styles.dialogBtnCancel,
                  pressed && styles.optionPressed,
                ]}
              >
                <Text style={styles.cancelText}>{cancelLabel}</Text>
              </Pressable>
            </View>
          </Pressable>
        </Pressable>
      </Modal>
    );
  }
  return (
    <Modal
      visible={visible}
      transparent
      animationType="fade"
      onRequestClose={onClose}
    >
      <Pressable
        style={styles.backdrop}
        onPress={onClose}
        accessibilityLabel={cancelLabel}
      >
        <Pressable style={styles.sheet} onPress={() => undefined}>
          <View style={styles.grab} />
          <Text style={styles.title}>{title}</Text>
          {message ? <Text style={styles.message}>{message}</Text> : null}
          <View style={styles.options}>
            {options.map((opt, oi) => (
              <Pressable
                key={`${opt.label}-${oi}`}
                onPress={() => {
                  onClose();
                  opt.onPress();
                }}
                accessibilityRole="button"
                accessibilityLabel={opt.label}
                hitSlop={6}
                style={({ pressed }) => [
                  styles.option,
                  pressed && styles.optionPressed,
                ]}
              >
                {opt.icon ? (
                  <View style={[styles.optionIcon, opt.danger && styles.optionIconDanger]}>
                    <Ionicons
                      name={opt.icon}
                      size={icon.md}
                      color={opt.danger ? colors.bad : colors.brandDeep}
                    />
                  </View>
                ) : null}
                <Text
                  style={[styles.optionText, opt.danger && styles.dangerText]}
                >
                  {opt.label}
                </Text>
              </Pressable>
            ))}
            <Pressable
              onPress={onClose}
              accessibilityRole="button"
              accessibilityLabel={cancelLabel}
              hitSlop={6}
              style={({ pressed }) => [
                styles.option,
                styles.cancelOption,
                pressed && styles.optionPressed,
              ]}
            >
              <Text style={styles.cancelText}>{cancelLabel}</Text>
            </Pressable>
          </View>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

/** Server error code -> app bhasha ka saaf message. */
export function useActionError(langOverride?: Lang): (e: unknown) => string {
  const { t: appT } = useI18n();
  const t = langOverride
    ? (key: string) => translateIn(langOverride, key)
    : appT;
  return (e: unknown) => {
    if (e instanceof ApiError) {
      switch (e.code) {
        case 'conflict':
          return t('app.err_conflict');
        case 'slot_taken':
          return t('app.err_slot_taken');
        case 'past_date':
        case 'horizon_exceeded':
          return t('app.err_past_date');
        case 'closed_day':
          return t('app.err_closed_day');
        case 'staff_break':
          return t('app.err_staff_break');
        case 'outside_hours':
        case 'reschedule_failed':
          return t('app.err_outside_hours');
        case 'undo_expired':
          return t('app.err_undo_expired');
        case 'high_discount_confirm_required':
          return t('app.err_high_discount');
        case 'network_error':
        case 'timeout':
          return t('audit.err_network');
        case 'rate_limited':
          return t('audit.err_rate');
        case 'forbidden':
        case 'unauthorized':
          return t('audit.err_forbidden');
        case 'server_error':
          // Server ka angrezi message hu-bahu nahi (audit medium:
          // error bhasha me).
          return t('app.err_server');
        case 'validation_error':
          return t('audit.err_validation');
        case 'google_setup_pending':
          return t('settings.google_setup_pending');
        default:
          return t('app.action_failed');
      }
    }
    return t('app.action_failed');
  };
}

/** Action ke baad judi hui saari list taaza — badge samet. */
export function refreshAfterAction(qc: QueryClient): void {
  void qc.invalidateQueries({ queryKey: ['bookings'] });
  void qc.invalidateQueries({ queryKey: ['booking'] });
  void qc.invalidateQueries({ queryKey: ['home'] });
  void qc.invalidateQueries({ queryKey: ['approvals'] });
  void qc.invalidateQueries({ queryKey: ['notifications'] });
  void qc.invalidateQueries({ queryKey: ['leads'] });
  void qc.invalidateQueries({ queryKey: ['more'] });
}

/** Web _title_name jaisa: "prakash" -> "Prakash", number waisa hi. */
export function displayName(name: string): string {
  const text = name.trim();
  if (!text || /^\d/.test(text)) return text;
  return text
    .split(/\s+/)
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(' ');
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: colors.scrim,
    justifyContent: 'flex-end',
    padding: 16,
  },
  centerBackdrop: {
    flex: 1,
    backgroundColor: colors.scrim,
    justifyContent: 'center',
    padding: 18,
  },
  sheet: {
    backgroundColor: colors.surface,
    borderRadius: radius.sheet,
    padding: 16,
    paddingTop: 10,
    gap: 8,
    ...shadow.raised,
  },
  dialog: {
    backgroundColor: colors.surface,
    borderRadius: radius.sheet,
    padding: 18,
    gap: 6,
    width: '100%',
    maxWidth: 400,
    alignSelf: 'center',
    ...shadow.raised,
  },
  grab: {
    width: 40,
    height: 4,
    borderRadius: 2,
    backgroundColor: colors.lineStrong,
    alignSelf: 'center',
    marginBottom: 8,
  },
  title: { fontFamily: fonts.bodyBold, fontSize: type.dialogTitle, color: colors.brandInk },
  message: {
    fontFamily: fonts.body,
    fontSize: type.body,
    lineHeight: 21,
    color: colors.ink3,
  },
  dialogBtns: { flexDirection: 'row', gap: 8, marginTop: 8 },
  dialogBtn: {
    flex: 1,
    minHeight: 44,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  dialogBtnPrimary: { backgroundColor: colors.brand },
  dialogBtnDanger: { backgroundColor: colors.badSolid },
  dialogBtnCancel: {
    backgroundColor: colors.surface,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
  },
  dialogBtnPressed: { opacity: 0.85, transform: [{ scale: 0.98 }] },
  dialogBtnTextLight: {
    fontFamily: fonts.bodyBold,
    fontSize: type.title,
    color: '#fff',
    textAlign: 'center',
  },
  options: { marginTop: 10, gap: 8 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    minHeight: 48,
    borderRadius: radius.card,
    paddingVertical: 6,
    paddingHorizontal: 13,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  optionIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  optionIconDanger: { backgroundColor: colors.badBg },
  optionPressed: { backgroundColor: colors.accentSoft },
  optionText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.title,
    color: colors.brandInk,
  },
  dangerText: { color: colors.bad },
  cancelOption: { justifyContent: 'center', borderColor: colors.line, minHeight: 44 },
  cancelText: {
    fontFamily: fonts.bodyBold,
    fontSize: type.title,
    color: colors.ink3,
    textAlign: 'center',
  },
});
