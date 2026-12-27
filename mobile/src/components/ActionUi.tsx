// Step 4 write action ke saajhe hisse: web jaisa confirm dialog,
// ... menu wali sheet, error code se sahi bhasha wala message,
// aur action ke baad cache taaza karna.
// Error mapping saaf hai: server ka code hi tay karega message,
// server slow ho to wrong-password jaisi galat baat kabhi nahi.
import { Ionicons } from '@expo/vector-icons';
import type { QueryClient } from '@tanstack/react-query';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { ApiError } from '../api/client';
import { useI18n } from '../i18n';
import { colors, fonts } from '../theme';

export interface SheetOption {
  label: string;
  icon?: keyof typeof Ionicons.glyphMap;
  danger?: boolean;
  onPress: () => void;
}

/** Web ke data-confirm dialog jaisi sheet: sawaal upar, haan/na
 *  neeche. Menu ke liye message khaali rakho, options de do. */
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
          <Text style={styles.title}>{title}</Text>
          {message ? <Text style={styles.message}>{message}</Text> : null}
          <View style={styles.options}>
            {options.map((opt) => (
              <Pressable
                key={opt.label}
                onPress={() => {
                  onClose();
                  opt.onPress();
                }}
                accessibilityRole="button"
                accessibilityLabel={opt.label}
                style={({ pressed }) => [
                  styles.option,
                  pressed && styles.optionPressed,
                ]}
              >
                {opt.icon ? (
                  <Ionicons
                    name={opt.icon}
                    size={19}
                    color={opt.danger ? '#DC2626' : colors.brandDeep}
                  />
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
export function useActionError(): (e: unknown) => string {
  const { t } = useI18n();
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
          return t('app.load_error');
        case 'validation_error':
          return t('app.date_time_hint');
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
    backgroundColor: 'rgba(15,42,80,0.45)',
    justifyContent: 'flex-end',
    padding: 16,
  },
  sheet: {
    backgroundColor: '#fff',
    borderRadius: 20,
    padding: 20,
    gap: 8,
    shadowColor: '#0F2A50',
    shadowOpacity: 0.18,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 10 },
    elevation: 8,
  },
  title: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  message: {
    fontFamily: fonts.body,
    fontSize: 14.5,
    lineHeight: 21,
    color: '#45698C',
  },
  options: { marginTop: 10, gap: 8 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    minHeight: 52,
    borderRadius: 14,
    paddingHorizontal: 16,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
  },
  optionPressed: { backgroundColor: colors.accentSoft },
  optionText: {
    fontFamily: fonts.bodyBold,
    fontSize: 15,
    color: colors.brandInk,
  },
  dangerText: { color: '#DC2626' },
  cancelOption: { justifyContent: 'center', borderColor: colors.line },
  cancelText: {
    fontFamily: fonts.bodyBold,
    fontSize: 15,
    color: '#45698C',
  },
});
