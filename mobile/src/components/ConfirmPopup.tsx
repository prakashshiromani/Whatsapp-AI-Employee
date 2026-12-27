// ConfirmPopup — web dashboard jaisa beech-me-aane-wala popup
// (Prakash 27 Dec 2026: "Sure? / Deactivate Mohan? They will not
// get new bookings. / [Yes, sure] [No]" side-by-side).
// Neeche-se-aane-wala bottom sheet HAR confirm ke liye band hai —
// jahan bhi confirm chahiye, yahi component use karo.
//
// API:
//   <ConfirmPopup
//     visible={bool}
//     title="Sure?"            // optional, default "Sure?"
//     message="Deactivate Mohan? They will not get new bookings."
//     confirmLabel="Yes, sure" // optional, default "Yes, sure"
//     cancelLabel="No"         // optional, default "No"
//     danger={false}           // true = confirm button laal
//     busy={false}             // true = confirm par spinner, dono band
//     onConfirm={() => ...}
//     onCancel={() => ...}     // No / backdrop / Android back
//   />
import { ActivityIndicator, Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, fonts } from '../theme';
import { Gradient, GRADIENTS } from './Gradient';

export interface ConfirmPopupProps {
  visible: boolean;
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
  title = 'Sure?',
  message,
  confirmLabel = 'Yes, sure',
  cancelLabel = 'No',
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmPopupProps) {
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
        accessibilityLabel={cancelLabel}
        disabled={busy}
        onPress={onCancel}
      >
        {/* Card par tap backdrop tak na jaye */}
        <Pressable style={styles.card} onPress={() => undefined} accessibilityViewIsModal>
          <Text style={styles.title}>{title}</Text>
          <Text style={styles.message}>{message}</Text>
          <View style={styles.btnRow}>
            <Pressable
              onPress={onConfirm}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={confirmLabel}
              accessibilityState={{ disabled: busy, busy }}
              style={({ pressed }) => [styles.btnOuter, pressed && !busy && styles.btnPressed]}
            >
              {danger ? (
                <View style={[styles.btn, styles.btnDanger, busy && styles.btnBusy]}>
                  {busy ? (
                    <ActivityIndicator color="#fff" />
                  ) : (
                    <Text style={styles.btnTextLight}>{confirmLabel}</Text>
                  )}
                </View>
              ) : (
                <Gradient colors={GRADIENTS.primary} style={[styles.btn, busy && styles.btnBusy]}>
                  {busy ? (
                    <ActivityIndicator color="#fff" />
                  ) : (
                    <Text style={styles.btnTextLight}>{confirmLabel}</Text>
                  )}
                </Gradient>
              )}
            </Pressable>
            <Pressable
              onPress={onCancel}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={cancelLabel}
              accessibilityState={{ disabled: busy }}
              style={({ pressed }) => [
                styles.btnOuter,
                styles.btn,
                styles.btnCancel,
                busy && styles.btnBusy,
                pressed && !busy && styles.btnPressed,
              ]}
            >
              <Text style={styles.btnTextCancel}>{cancelLabel}</Text>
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
    maxWidth: 480,
    backgroundColor: colors.surface,
    borderRadius: 20,
    paddingHorizontal: 20,
    paddingTop: 20,
    paddingBottom: 18,
    gap: 10,
    shadowColor: '#14509E',
    shadowOpacity: 0.25,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 8 },
    elevation: 8,
  },
  title: { fontFamily: fonts.bodyBold, fontSize: 19, color: colors.brandInk },
  message: { fontFamily: fonts.body, fontSize: 15, lineHeight: 22, color: colors.ink2 },
  btnRow: { flexDirection: 'row', gap: 12, marginTop: 8 },
  btnOuter: { flex: 1 },
  btn: {
    minHeight: 52,
    borderRadius: 13,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 12,
  },
  btnDanger: { backgroundColor: '#DC2626' },
  btnCancel: { borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff' },
  btnBusy: { opacity: 0.65 },
  btnPressed: { transform: [{ scale: 0.97 }] },
  btnTextLight: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: '#fff' },
  btnTextCancel: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandDeep },
});
