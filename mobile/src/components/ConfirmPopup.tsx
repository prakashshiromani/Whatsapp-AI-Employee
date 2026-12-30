// ConfirmPopup — professional beech-me-aane-wala confirm modal
// (Prakash 27-28 Dec 2026: bada safed Alert popup band — har
// confirm yahi design: upar gradient icon tile, bold title, ek
// line sub-text, neeche [No] [Yes] side-by-side, left halka grey,
// right gradient blue. Bahar tap / Android back = band, kuch
// nahi hota.)
//
// API:
//   <ConfirmPopup
//     visible={bool}
//     icon="refresh"          // optional Ionicons naam
//     title="Sure?"            // optional, default "Sure?"
//     message="Deactivate Mohan? They will not get new bookings."
//     confirmLabel="Yes, sure" // optional, default "Yes, sure"
//     cancelLabel="No"         // optional, default "No"
//     danger={false}           // true = confirm button + tile laal
//     busy={false}             // true = confirm par spinner, dono band
//     onConfirm={() => ...}
//     onCancel={() => ...}     // No / backdrop / Android back
//   />
import { Ionicons } from '@expo/vector-icons';
import { ActivityIndicator, Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, fonts } from '../theme';
import { useI18n } from '../i18n';
import { Gradient, GRADIENTS } from './Gradient';

export interface ConfirmPopupProps {
  visible: boolean;
  icon?: keyof typeof Ionicons.glyphMap;
  title?: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmPopup({
  visible,
  icon,
  title,
  message,
  confirmLabel,
  cancelLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmPopupProps) {
  const { t } = useI18n();
  const titleText = title ?? t('hf.sure');
  const confirmText = confirmLabel ?? t('doc.yes_sure');
  const cancelText = cancelLabel ?? t('common.confirm_no');
  return (
    <Modal
      visible={visible}
      transparent
      animationType="fade"
      onRequestClose={() => {
        if (!busy) onCancel();
      }}
    >
      <Pressable
        style={styles.backdrop}
        accessibilityRole="button"
        accessibilityLabel={cancelText}
        disabled={busy}
        onPress={onCancel}
      >
        {/* Card par tap backdrop tak na jaye */}
        <Pressable style={styles.card} onPress={() => undefined} accessibilityViewIsModal>
          {icon ? (
            danger ? (
              <View style={[styles.iconTile, styles.iconTileDanger]}>
                <Ionicons name={icon} size={22} color="#DC2626" />
              </View>
            ) : (
              <Gradient colors={GRADIENTS.primary} style={styles.iconTile}>
                <Ionicons name={icon} size={22} color="#fff" />
              </Gradient>
            )
          ) : null}
          <Text style={[styles.title, icon ? styles.centered : null]}>{titleText}</Text>
          <Text style={[styles.message, icon ? styles.centered : null]}>{message}</Text>
          <View style={styles.btnRow}>
            <Pressable
              onPress={onCancel}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={cancelText}
              accessibilityState={{ disabled: busy }}
              hitSlop={6}
              style={({ pressed }) => [
                styles.btnOuter,
                styles.btn,
                styles.btnCancel,
                busy && styles.btnBusy,
                pressed && !busy && styles.btnPressed,
              ]}
            >
              <Text style={styles.btnTextCancel}>{cancelText}</Text>
            </Pressable>
            <Pressable
              onPress={onConfirm}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={confirmText}
              accessibilityState={{ disabled: busy, busy }}
              hitSlop={6}
              style={({ pressed }) => [styles.btnOuter, pressed && !busy && styles.btnPressed]}
            >
              {danger ? (
                <View style={[styles.btn, styles.btnDanger, busy && styles.btnBusy]}>
                  {busy ? (
                    <ActivityIndicator color="#fff" />
                  ) : (
                    <Text style={styles.btnTextLight}>{confirmText}</Text>
                  )}
                </View>
              ) : (
                <Gradient colors={GRADIENTS.primary} style={[styles.btn, busy && styles.btnBusy]}>
                  {busy ? (
                    <ActivityIndicator color="#fff" />
                  ) : (
                    <Text style={styles.btnTextLight}>{confirmText}</Text>
                  )}
                </Gradient>
              )}
            </Pressable>
          </View>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

export default ConfirmPopup;

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: 'rgba(20, 48, 84, 0.45)',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 18,
  },
  card: {
    width: '100%',
    maxWidth: 400,
    backgroundColor: colors.surface,
    borderRadius: 20,
    paddingHorizontal: 18,
    paddingTop: 18,
    paddingBottom: 16,
    gap: 6,
    shadowColor: '#14509E',
    shadowOpacity: 0.25,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 8 },
    elevation: 8,
  },
  iconTile: {
    width: 46,
    height: 46,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'center',
    marginBottom: 2,
    shadowColor: '#1D7FE0',
    shadowOpacity: 0.3,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 4 },
    elevation: 4,
  },
  iconTileDanger: { backgroundColor: '#FDECEC', shadowColor: '#DC2626', shadowOpacity: 0.12 },
  title: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  message: { fontFamily: fonts.body, fontSize: 14, lineHeight: 20, color: colors.ink2 },
  centered: { textAlign: 'center' },
  btnRow: { flexDirection: 'row', gap: 8, marginTop: 8 },
  btnOuter: { flex: 1 },
  btn: {
    minHeight: 44,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  btnDanger: { backgroundColor: '#DC2626' },
  btnCancel: { backgroundColor: '#EEF2F7' },
  btnBusy: { opacity: 0.65 },
  btnPressed: { transform: [{ scale: 0.97 }] },
  btnTextLight: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: '#fff' },
  btnTextCancel: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
});
